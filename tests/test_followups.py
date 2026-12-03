"""Follow-up and review emails: the cron endpoint, scheduling, opt-outs, marketing gating, and unsubscribe."""
import datetime

import pytest
from fastapi.testclient import TestClient

from app import app
from permit_packets import emails, followups, orders
from tests.test_orders import fresh_database  # noqa: F401


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("BUSINESS_POSTAL_ADDRESS", "Permit Packets, 123 Main St, El Cajon, CA 92020")
    monkeypatch.setenv("CREDITS_SECRET", "test-credits-secret")
    monkeypatch.setenv("REVIEW_URL", "https://reviews.example.com/permit")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://permits.example.com")
    monkeypatch.delenv("CRON_SECRET", raising=False)


@pytest.fixture
def outbox(monkeypatch):
    sent = []
    monkeypatch.setattr(emails, "send", lambda to, subject, text, html: sent.append((to, subject, text, html)) or True)
    return sent


def _parse(iso: str) -> datetime.datetime:
    value = datetime.datetime.fromisoformat(iso)
    if value.tzinfo is None:
        value = value.replace(tzinfo=datetime.timezone.utc)
    return value.astimezone(datetime.timezone.utc)


def make_order(source: str = "checkout", email: str = "buyer@example.com") -> dict:
    return orders.create_order(
        customer_email=email, tier="instant_packet", job_slug="ev-charger",
        address="123 Main St, El Cajon, CA 92020", jurisdiction_key="el-cajon-ca",
        payload={"city": "El Cajon", "state": "CA"}, source=source)


def at(order: dict, **kw) -> datetime.datetime:
    return _parse(order["created_at"]) + datetime.timedelta(**kw)


def subjects(outbox) -> list[str]:
    return [subject for _, subject, *_ in outbox]


def test_preview_followups_fire_once_at_the_right_age(outbox, env):
    order = make_order(source="preview_saved")
    assert followups.run(now=at(order, hours=1, seconds=1)) == {"preview_1h": 1}
    assert subjects(outbox) == ["Your permit packet preview is saved"]
    followups.run(now=at(order, hours=1, seconds=5))  # not again at the same age
    assert len(outbox) == 1
    assert followups.run(now=at(order, hours=24, seconds=1)) == {"preview_24h": 1}
    assert "What happens after you download" in subjects(outbox)
    assert followups.run(now=at(order, hours=72, seconds=1)) == {"preview_72h": 1}
    assert "Launch pricing ends Dec 31" in subjects(outbox)
    assert len(outbox) == 3


def test_checkout_followups_and_the_pay_link(outbox, env):
    order = make_order(source="checkout")
    assert followups.run(now=at(order, hours=1, seconds=1)) == {"checkout_1h": 1}
    to, subject, text, html = outbox[0]
    assert subject == "Your checkout is still open"
    assert f"/api/orders/{order['access_token']}/pay" in text
    assert followups.run(now=at(order, hours=24, seconds=1)) == {"checkout_24h": 1}
    assert "re-draft it free" in outbox[1][2] and "Full refund" not in outbox[1][2]


def test_followups_stop_after_the_email_pays(outbox, env):
    unpaid = make_order(source="preview_saved")
    paid = make_order(source="checkout")
    orders.set_status(paid["id"], "paid")  # this email has paid since the preview order was saved
    followups.run(now=at(unpaid, hours=72, seconds=1))
    assert outbox == []


def test_opted_out_emails_are_skipped(outbox, env):
    order = make_order(source="preview_saved")
    orders.add_optout(order["customer_email"])
    followups.run(now=at(order, hours=72, seconds=1))
    assert outbox == []


def test_no_marketing_goes_out_without_business_postal_address(outbox, env, monkeypatch, caplog):
    monkeypatch.delenv("BUSINESS_POSTAL_ADDRESS", raising=False)
    order = make_order(source="preview_saved")
    with caplog.at_level("WARNING", logger="permit_packets"):
        result = followups.run(now=at(order, hours=72, seconds=1))
    assert result == {} and outbox == []
    assert "BUSINESS_POSTAL_ADDRESS" in caplog.text


def test_72h_email_stops_after_dec_31_2026(outbox, env):
    after = datetime.datetime(2027, 1, 2, 0, 0, 0, tzinfo=datetime.timezone.utc)
    order = make_order(source="preview_saved")
    orders._run("UPDATE orders SET created_at = ? WHERE id = ?", ((after - datetime.timedelta(hours=72)).isoformat(), order["id"]))
    orders.record_email_event(order["id"], "preview_1h", after - datetime.timedelta(hours=71))
    orders.record_email_event(order["id"], "preview_24h", after - datetime.timedelta(hours=48))
    assert followups.run(now=after) == {} and outbox == []
    before = datetime.datetime(2026, 12, 30, 0, 0, 0, tzinfo=datetime.timezone.utc)
    order2 = make_order(source="preview_saved", email="p2@example.com")
    orders._run("UPDATE orders SET created_at = ? WHERE id = ?", ((before - datetime.timedelta(hours=72)).isoformat(), order2["id"]))
    orders.record_email_event(order2["id"], "preview_1h", before - datetime.timedelta(hours=71))
    orders.record_email_event(order2["id"], "preview_24h", before - datetime.timedelta(hours=48))
    assert followups.run(now=before) == {"preview_72h": 1}


def test_a_backlog_order_gets_only_the_latest_step(outbox, env):
    order = make_order(source="preview_saved")
    now = datetime.datetime(2026, 12, 1, 12, 0, 0, tzinfo=datetime.timezone.utc)
    orders._run("UPDATE orders SET created_at = ? WHERE id = ?", ((now - datetime.timedelta(hours=30)).isoformat(), order["id"]))
    assert followups.run(now=now) == {"preview_24h": 1}
    assert subjects(outbox) == ["What happens after you download"]
    assert orders.has_email_event(order["id"], "preview_1h")  # recorded, never emailed late
    assert not orders.has_email_event(order["id"], "preview_72h")  # not due yet
    followups.run(now=now)
    assert len(outbox) == 1


def test_an_order_older_than_four_days_gets_no_followup(outbox, env):
    order = make_order(source="preview_saved")
    now = datetime.datetime(2026, 12, 1, 12, 0, 0, tzinfo=datetime.timezone.utc)
    orders._run("UPDATE orders SET created_at = ? WHERE id = ?", ((now - datetime.timedelta(days=5)).isoformat(), order["id"]))
    assert followups.run(now=now) == {}
    assert outbox == []


def test_links_use_the_default_domain_without_public_base_url(outbox, env, monkeypatch):
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    order = make_order(source="checkout")
    followups.run(now=at(order, hours=1, seconds=1))
    _, _, text, html = outbox[0]
    assert f"https://myelectricalpermit.com/api/orders/{order['access_token']}/pay" in text
    assert "https://myelectricalpermit.com/email/unsubscribe" in text
    assert emails.unsubscribe_url("a@example.com").startswith("https://")


def test_reviewed_downloads_do_not_block_a_new_eligible_one(outbox, env):
    now = datetime.datetime(2026, 12, 1, 12, 0, 0, tzinfo=datetime.timezone.utc)
    for i in range(205):  # already-reviewed downloads would fill the cap if not excluded in SQL
        reviewed = make_order(source="checkout", email=f"r{i}@example.com")
        orders.set_status(reviewed["id"], "paid")
        orders.mark_downloaded(reviewed["id"])
        orders.record_email_event(reviewed["id"], "review_7d", now)
    eligible = make_order(source="checkout", email="eligible@example.com")
    orders.set_status(eligible["id"], "paid")
    orders.mark_downloaded(eligible["id"])
    orders._run("UPDATE orders SET downloaded_at = ?", ((now - datetime.timedelta(days=10)).isoformat(),))
    assert followups.run(now=now) == {"review_7d": 1}
    assert "How did your permit go?" in subjects(outbox)


def test_review_fires_after_seven_days(outbox, env):
    order = make_order(source="checkout", email="reviewer@example.com")
    orders.set_status(order["id"], "paid")
    orders.mark_downloaded(order["id"])
    downloaded = orders.get_by_id(order["id"])["downloaded_at"]
    result = followups.run(now=_parse(downloaded) + datetime.timedelta(days=7, seconds=1))
    assert result == {"review_7d": 1}
    assert "How did your permit go?" in subjects(outbox)
    followups.run(now=_parse(downloaded) + datetime.timedelta(days=10))  # recorded, not sent twice
    assert len(outbox) == 1


def test_review_is_skipped_without_review_url(outbox, env, monkeypatch):
    monkeypatch.delenv("REVIEW_URL", raising=False)
    order = make_order(source="checkout")
    orders.set_status(order["id"], "paid")
    orders.mark_downloaded(order["id"])
    downloaded = orders.get_by_id(order["id"])["downloaded_at"]
    assert followups.run(now=_parse(downloaded) + datetime.timedelta(days=8)) == {}
    assert outbox == []


def test_followups_carry_the_unsubscribe_link_and_postal_address(outbox, env):
    order = make_order(source="checkout")
    followups.run(now=at(order, hours=1, seconds=1))
    _, _, text, html = outbox[0]
    assert "email/unsubscribe?token=" in text and "email/unsubscribe?token=" in html
    assert "123 Main St, El Cajon, CA 92020" in text


def test_cron_requires_the_secret(client, env, monkeypatch):
    monkeypatch.setenv("CRON_SECRET", "the-secret")
    assert client.post("/api/cron/emails").status_code == 401
    assert client.post("/api/cron/emails", headers={"X-Cron-Secret": "wrong"}).status_code == 401
    assert client.post("/api/cron/emails", headers={"X-Cron-Secret": "the-secret"}).status_code == 200
    monkeypatch.delenv("CRON_SECRET")
    assert client.post("/api/cron/emails", headers={"X-Cron-Secret": "the-secret"}).status_code == 401


def test_unsubscribe_page_adds_an_optout(client, env):
    token = emails.unsubscribe_token("Buyer@Example.com")
    response = client.get(f"/email/unsubscribe?token={token}")
    assert response.status_code == 200 and "noindex" in response.text
    assert orders.is_opted_out("buyer@example.com")
    bad = client.get("/email/unsubscribe?token=nope")
    assert bad.status_code == 200 and not orders.is_opted_out("nope@example.com")

def test_followups_highlight_48h_redraft_autocad_and_never_say_60_days(outbox, env):
    order = make_order(source="preview_saved")
    followups.run(now=at(order, hours=1, seconds=1))
    followups.run(now=at(order, hours=24, seconds=1))
    followups.run(now=at(order, hours=72, seconds=1))
    bodies = [text for _, _, text, _ in outbox]
    assert all("60 days" not in b for b in bodies)
    assert "within 48 hours" in bodies[0] and "AutoCAD (.dwg + .dxf)" in bodies[0]
    assert "within 48 hours" in bodies[1] and "CAD drafter" in bodies[1]
    assert "/pro-credits/" in bodies[2] and "AutoCAD (.dwg + .dxf)" in bodies[2]
