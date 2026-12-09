"""The public site pages: templates, routes, sitemaps, robots and the trailing-slash rule.

Pages render through Jinja templates in permit_packets/templates (base.html is the layout). Pages whose
content has not shipped yet are placeholders: they answer with noindex,follow and stay out of the sitemaps
until their entry in seo.PAGES is flipped to indexable=True.
"""
from __future__ import annotations

import html

import datetime
import json
import logging
import re
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from markupsafe import Markup
from jinja2 import Environment, FileSystemLoader, select_autoescape
from starlette.requests import Request

from permit_packets import content, locations, retention, seo, sitedata
from permit_packets import content_dates
from permit_packets import pricing as price_book  # the route function below is also called pricing
from permit_packets import faq as faq_data
from permit_packets.jurisdictions import KNOWN, filing_line, job_phrase

log = logging.getLogger("permit_packets")

TEMPLATES = Path(__file__).parent / "templates"
SAMPLE_ADDRESS = "453 Brockton St, El Cajon, CA 92020"  # the sample job (tools/make_sample.py)
CONTENT_DATE = "2026-11-16"  # when the pages registered below last changed
LAST_REVIEWED = datetime.date.fromisoformat(CONTENT_DATE).strftime("%B %-d, %Y")

env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html"]), trim_blocks=False)
env.globals.update(
    nav_who=sitedata.NAV_WHO, nav_links=sitedata.NAV_LINKS, nav_calcs=sitedata.NAV_CALCS,
    nav_calcs_all=sitedata.NAV_CALCS_ALL,
    jobs=list(sitedata.JOBS.values()), sample_address=SAMPLE_ADDRESS, asset_version="")



def permits_live() -> bool:
    """Navigation always links the city hubs; only indexing is gated."""
    return True


def fill(text: str) -> Markup:
    """Replace {permits} (a link to the city guides once they are live, plain words until then) and the price
    tokens {price:TIER}, {regular:TIER} and {launch_end}."""
    link = '<a href="/permits/">our city permit guides</a>' if permits_live() else "your city's building department"
    return Markup(price_book.resolve(text.replace("{permits}", link)))


def prices_script() -> str:
    """The <script> that hands the current prices to JS and the static pages as window.PP_PRICES."""
    data = json.dumps(price_book.prices_json()).replace("<", "\\u003c")
    return f"<script>window.PP_PRICES = {data};</script>"


def job_a(job) -> str:
    """A job with its article: 'an EV charger', 'a panel upgrade', 'a hot tub or 240V circuit'."""
    return job_phrase(getattr(job, "type_key", job), article=True)


env.filters["fill"] = fill
env.filters["job_a"] = job_a
env.filters["a_an"] = lambda s: ("an " if s[:1].lower() in "aeiou" or s.startswith("EV") else "a ") + s
env.globals["prices_script"] = lambda: Markup(prices_script())
env.globals.update(last_reviewed=LAST_REVIEWED, author=seo.AUTHOR, tiers=content.TIERS, pricing=price_book,
                   positioning=content.POSITIONING, guarantee=content.GUARANTEE,
                   guarantee_not_covered=content.GUARANTEE_NOT_COVERED, guarantee_how=content.GUARANTEE_HOW,
                   retention=retention)

router = APIRouter()
NO_CACHE = {"Cache-Control": "no-cache"}
PUBLIC_PAGE = {"Cache-Control": "public, max-age=300"}


def set_asset_version(version: str) -> None:
    env.globals["asset_version"] = version


def _context() -> dict:
    """Header and footer data. Links to the /permits/ pages stay out until those pages are indexable."""
    live = permits_live()
    return {"popular_cities": locations.popular_cities(), "state_links": locations.state_links(),
            "nav_permits": [item for item in sitedata.NAV_PERMITS if live or item[1] != "/permits/"],
            "city_count": len(KNOWN), "ga": seo.ga_snippet()}


def render(template: str, *, meta, jsonld: list[dict] | None = None, crumbs: list[tuple[str, str]] | None = None,
           final_cta: bool = False, status_code: int = 200, headers: dict | None = None, **context) -> HTMLResponse:
    blocks = list(jsonld or [])
    if crumbs:
        blocks.append(seo.breadcrumb(crumbs))
    extra: dict = {}
    canonical = re.search(r'<link\s+rel="canonical"\s+href="([^"]*)"', str(meta))
    if canonical:
        path = urlsplit(html.unescape(canonical.group(1))).path or "/"
        extra["last_reviewed"] = content_dates.display_date(content_dates.date_for(path, CONTENT_DATE))
    body = env.get_template(template).render(
        meta=meta, jsonld=seo.jsonld_scripts(blocks), crumbs=crumbs, final_cta=final_cta,
        **{**_context(), **extra}, **context)
    return HTMLResponse(price_book.resolve(body), status_code=status_code, headers=headers or PUBLIC_PAGE)


def footer_html() -> str:
    """The site footer as a string, for the pages that are still plain static HTML (order, admin, 404)."""
    return env.get_template("partials/footer.html").render(**_context())


# ---- The trailing-slash rule ----

SLASH_EXEMPT_PREFIXES = ("/api/", "/order/", "/admin", "/assets/", "/credits/confirm")


async def trailing_slash(request: Request, call_next):
    """A GET without the trailing slash is a 301 to the slash version. Files (/robots.txt, /sitemap.xml,
    /favicon.ico, /llms.txt), /api/*, /order/* and /admin* are left alone."""
    path = request.url.path
    if (request.method in ("GET", "HEAD") and path != "/" and not path.endswith("/")
            and not path.startswith(SLASH_EXEMPT_PREFIXES) and "." not in path.rsplit("/", 1)[-1]):
        target = path + "/" + (f"?{request.url.query}" if request.url.query else "")
        return RedirectResponse(target, status_code=301)
    return await call_next(request)


# ---- Home ----

seo.register("/", "Home", indexable=True, lastmod=content_dates.date_for("/", CONTENT_DATE))


def _plain(fragment: str) -> str:
    import html as htmllib
    return htmllib.unescape(re.sub(r"<[^>]+>", "", fragment)).strip()


JOB_CARDS = {
    "ev-charger": "Site plan, single-line diagram and load calc for a Level 2 charger",
    "panel-upgrade": "Riser diagram and load calculation for a service or panel upgrade",
    "subpanel": "Feeder schedule, voltage drop and load calc for a new subpanel",
    "hot-tub-240v": "Plans for a hot tub, sauna, heat pump or mini-split circuit",
    "generator": "Single-line diagram, site plan and load calc for a generator interlock or transfer switch",
    "solar-battery": "Single-line diagram, NEC 705.12 120% busbar calc and site plan for solar PV & battery storage",
}


@router.api_route("/", methods=["GET", "HEAD"])
def home() -> Response:
    qas = [(_plain(question), _plain(answer)) for question, answer in faq_data.FAQ]
    return render(
        "home.html", meta=seo.page_meta(seo.HOME_TITLE, seo.HOME_DESCRIPTION, "/", robots=seo.robots_for("/")),
        jsonld=[seo.website(), seo.organization(), seo.product_offers(), seo.faq(qas)], final_cta=True, headers=NO_CACHE,
        faq=faq_data.FAQ, verification=seo.verification_tags(),
        who_cards=who_cards(), job_links=job_links())


# ---- The wizard ----

JOB_TYPE_MAP = {job.slug: job.type_key for job in sitedata.JOBS.values()}


@router.api_route("/start/", methods=["GET", "HEAD"])
def start(request: Request, job: str = "", city: str = "", address: str = "", role: str = "", tier: str = "") -> Response:
    """The four-step wizard. job, city, address, role and tier prefill it; the canonical is always the bare /start/."""
    role = role if role in sitedata.ROLES else sitedata.DEFAULT_ROLE
    tier_key = sitedata.recommended_tier(role, tier)
    known_city = sitedata.city_by_key(city)
    prefill = SimpleNamespace(
        job_key=JOB_TYPE_MAP.get(job, ""), role=role, tier=tier_key, tier_key=tier_key,
        tier_explicit=tier in sitedata.TIER_PARAMS, address=address.strip()[:200],
        city_label=known_city.label if known_city else "")
    for k, v in request.query_params.items():
        if k.isidentifier() and not hasattr(prefill, k): setattr(prefill, k, v)
    meta = seo.page_meta(
        "Start Your Free Permit Packet Preview | Permit Packets",
        "Enter any US property address to preview a residential electrical permit packet free. Starting at {price:load_calc}.",
        "/start/", robots="noindex,follow")
    return render(
        "start.html", meta=meta, prefill=prefill, roles=sitedata.ROLES, job_map_json=json.dumps(JOB_TYPE_MAP),
        jsonld=[seo.webapp("Permit Packets", "/start/")], crumbs=[("Home", "/"), ("Start", "/start/")],
        headers=NO_CACHE)


# ---- Content pages: job hubs, audience pages, sample, pricing, FAQ, about ----

def who_cards() -> list[tuple[str, str, str]]:
    """One card per audience, in the header menu's order."""
    by_path = {a.path: a for a in content.AUDIENCES.values()}
    return [(path, by_path[path].crumb, by_path[path].benefit) for _label, path in sitedata.NAV_WHO]


def job_links() -> list[tuple[str, str, str]]:
    return [(h.path, h.crumb, JOB_CARDS[h.slug]) for h in content.HUBS.values()]


def _qas(pairs) -> list[tuple[str, str]]:
    """(question, plain answer) for the FAQPage structured data from (question, answer, ...) tuples."""
    return [(_plain(str(fill(item[0]))), _plain(str(fill(item[1])))) for item in pairs]


def _register_content(path: str, name: str) -> None:
    seo.register(path, name, indexable=True, lastmod=content_dates.date_for(path, CONTENT_DATE))


def _hub_page(hub: content.Hub):
    _register_content(hub.path, hub.h1)
    cities = locations.city_job_links(hub.slug)
    city_links = cities

    def handler() -> Response:
        return render(
            "hub.html", meta=seo.page_meta(hub.title, hub.description, hub.path, robots=seo.robots_for(hub.path)),
            jsonld=[seo.product_offers(), seo.faq(_qas(hub.faqs))],
            crumbs=[("Home", "/"), (hub.crumb, hub.path)], final_cta=True,
            hub=hub, cities=cities, city_links=city_links, who_cards=who_cards())

    router.add_api_route(hub.path, handler, methods=["GET", "HEAD"], include_in_schema=False)


def _audience_page(aud: content.Audience):
    _register_content(aud.path, aud.h1)
    tier = next(t for t in content.TIERS if t[0] == aud.tier_key)

    def handler() -> Response:
        return render(
            "audience.html", meta=seo.page_meta(aud.title, aud.description, aud.path, robots=seo.robots_for(aud.path)),
            jsonld=[seo.faq(_qas(aud.faqs))],
            crumbs=[("Home", "/"), (aud.crumb, aud.path)],
            final_cta=True, aud=aud, tier=tier, job_links=job_links())

    router.add_api_route(aud.path, handler, methods=["GET", "HEAD"], include_in_schema=False)


for _hub in content.HUBS.values():
    _hub_page(_hub)
for _aud in content.AUDIENCES.values():
    _audience_page(_aud)

SAMPLE_PATH = "/sample-packet/"
SAMPLE_H1 = "Sample EV Charger Permit Packet (El Cajon, CA)"
_register_content(SAMPLE_PATH, SAMPLE_H1)


@router.api_route(SAMPLE_PATH, methods=["GET", "HEAD"], include_in_schema=False)
def sample_packet() -> Response:
    sheets = []
    for stem, number, title, _size, notes in content.SAMPLE_SHEETS:
        label = f"Sheet {number}: {title}" if number else title
        sheets.append({"stem": stem, "label": label, "title": title, "notes": notes})
    images = [seo.image_object(f"Sample EV charger permit packet, {sheet['label']}",
                               f"/assets/samples/{sheet['stem']}-1000.webp", sheet["notes"][0], 1000, 1294)
              for sheet in sheets]
    meta = seo.page_meta(
        "Sample EV Charger Permit Packet (El Cajon, CA)",
        "See a finished EV charger permit packet sheet by sheet: site plan, single-line diagram, load calculation and data sheet. El Cajon, CA.",
        SAMPLE_PATH, robots=seo.robots_for(SAMPLE_PATH))
    return render("sample.html", meta=meta, jsonld=images, crumbs=[("Home", "/"), ("Sample Packet", SAMPLE_PATH)],
                  final_cta=True, sheets=sheets, hubs=list(content.HUBS.values()), job_links=job_links())


PRICING_PATH = "/pricing/"
_register_content(PRICING_PATH, "Permit Packet Pricing")


@router.api_route(PRICING_PATH, methods=["GET", "HEAD"], include_in_schema=False)
def pricing() -> Response:
    meta = seo.page_meta(
        "Permit Packet Pricing: {price:load_calc}, {price:instant_packet} and {price:city_checked_24h} | Permit Packets",
        "Three packages: {price:load_calc} Panel Capacity Report, {price:instant_packet} complete permit packet, {price:city_checked_24h} city-checked in 24 hours. Free watermarked preview.",
        PRICING_PATH, robots=seo.robots_for(PRICING_PATH))
    return render("pricing.html", meta=meta, jsonld=[seo.product_offers(), seo.faq(_qas(content.PRICING_FAQS))],
                  crumbs=[("Home", "/"), ("Pricing", PRICING_PATH)], final_cta=True, faqs=content.PRICING_FAQS)


PRO_CREDITS_PATH = "/pro-credits/"
PRO_CREDITS_TITLE = "Prepaid Permit Packet Credits for Electricians & Contractors"
_register_content(PRO_CREDITS_PATH, PRO_CREDITS_TITLE)


PRO_CREDITS_STEPS = [
    ("Buy a pack once", "Check out with your shop or office email via Square. Your credit balance is ready in minutes and valid for 12 months."),
    ("Preview any job free", "Enter the job address and inspect every watermarked sheet first. At the package step, choose Electrician or Contractor, then Use a prepaid credit."),
    ("One-click email unlock", "Enter the email the pack was bought with. We send a confirmation link; opening it spends one credit and unlocks the full PDF, site photos, and AutoCAD files."),
]

PRO_CREDITS_FAQS = [
    ("Can my whole shop or office manager share one credit pack?",
     "Yes. Credits are tied to the purchase email address. Anyone on your team who enters that email at checkout triggers a confirmation link to that inbox, so an office manager or master electrician controls every credit spent."),
    ("Do unused credits expire?",
     "Credits stay valid for 12 months from the date of purchase. You can use them across any residential job type—EV chargers, panel upgrades, subpanels, generators, hot tubs, or solar and battery—in any U.S. city."),
    ("Can I preview a packet before spending a credit?",
     "Yes. Every job starts with a free watermarked preview of all sheets and NEC 220 load calculations. No credit is deducted until you explicitly unlock and download the clean packet."),
    ("What does one credit cover—and what is not included?",
     "One credit unlocks one complete Instant Permit Packet (site plan, single-line diagram, NEC 220 load calculation, panel schedule, UL cut sheets, labeled site photos, and editable AutoCAD .dwg and .dxf files). Credits do not pay for the 24-Hour City-Checked Packet or the standalone Panel Capacity Report. See <a href=\"/pricing/\">pricing</a> for single-packet options."),
    ("What if a city plan reviewer flags an error in my packet?",
     content.GUARANTEE),
]


@router.api_route(PRO_CREDITS_PATH, methods=["GET", "HEAD"], include_in_schema=False)
def pro_credits() -> Response:
    meta = seo.page_meta(
        PRO_CREDITS_TITLE,
        "Prepaid packs of Instant Permit Packet credits for electricians and contractors. Good for 12 months, any job type, any city.",
        PRO_CREDITS_PATH, robots=seo.robots_for(PRO_CREDITS_PATH))
    qas = [(_plain(q), _plain(str(fill(a)))) for q, a in PRO_CREDITS_FAQS]
    return render(
        "pro_credits.html",
        meta=meta,
        jsonld=[seo.pack_catalog(PRO_CREDITS_PATH), seo.faq(qas)],
        crumbs=[("Home", "/"), ("Prepaid Credits", PRO_CREDITS_PATH)],
        final_cta=True,
        packs=list(price_book.PACKS),
        guarantee=content.GUARANTEE,
        how_steps=PRO_CREDITS_STEPS,
        faqs=PRO_CREDITS_FAQS,
    )


FAQ_PATH = "/faq/"
_register_content(FAQ_PATH, "Permit Packets FAQ")


def _faq_groups() -> list[tuple[str, str, list[tuple[str, str]]]]:
    """(heading, id, [(question, answer html)]). The hub and audience answers live on their own pages: here each
    gets a one-line summary and a link, so no answer is worded twice."""
    home = list(faq_data.FAQ)
    money = [qa for qa in home if qa[0] in ("How does payment work?", "Can I get a refund?")]
    money.append(("What is the re-draft guarantee?", " ".join((
        content.GUARANTEE, "Not covered: " + content.GUARANTEE_NOT_COVERED, "How to claim: " + content.GUARANTEE_HOW))))
    general = [qa for qa in home if qa not in money]
    pricing_items = [(q, f'{short} <a href="{PRICING_PATH}">See pricing</a>.') for q, _a, short in content.PRICING_FAQS[:4]]
    by_job = [(q, f'{short} <a href="{hub.path}#faq">Details on the {hub.crumb} page</a>.')
              for hub in content.HUBS.values() for q, _a, short in hub.faqs]
    by_role = [(q, f'{short} <a href="{aud.path}#faq">Details for {aud.crumb.lower()}</a>.')
               for aud in content.AUDIENCES.values() for q, _a, short in aud.faqs]
    return [("General", "general", general), ("Pricing & refunds", "pricing", money + pricing_items),
            ("By job", "by-job", by_job), ("By role", "by-role", by_role)]


@router.api_route(FAQ_PATH, methods=["GET", "HEAD"], include_in_schema=False)
def faq_page() -> Response:
    groups = _faq_groups()
    meta = seo.page_meta(
        "Permit Packets FAQ: Pricing, Jobs, Cities | Permit Packets",
        "Answers about electrical permit packets: what is included, pricing and refunds, each job type and who it is for.",
        FAQ_PATH, robots=seo.robots_for(FAQ_PATH))
    qas = [(_plain(q), _plain(str(fill(a)))) for _h, _i, items in groups for q, a in items]
    return render("faq.html", meta=meta, jsonld=[seo.faq(qas)], crumbs=[("Home", "/"), ("FAQ", FAQ_PATH)],
                  final_cta=True, groups=groups)


ABOUT_PATH = "/about/"
_register_content(ABOUT_PATH, "About Permit Packets")


@router.api_route(ABOUT_PATH, methods=["GET", "HEAD"], include_in_schema=False)
def about() -> Response:
    meta = seo.page_meta(
        "About Permit Packets | Permit Packets",
        "Permit Packets is an automated drafting and NEC calculation tool by Lilos Growth. How packets are built and how city checklists are verified.",
        ABOUT_PATH, robots=seo.robots_for(ABOUT_PATH))
    cities = [{"label": city.label, "verified": city.rules_date, "url": city.website,
               "source": city.website_label or "Official source"} for city in sitedata.known_cities()]
    return render("about.html", meta=meta, jsonld=[seo.organization()], crumbs=[("Home", "/"), ("About", ABOUT_PATH)],
                  final_cta=True, build_steps=content.ABOUT_STEPS, cities=cities)


# ---- Placeholders: an H1 and "Coming soon", noindex until their content prompt ships ----

def _placeholder(path: str, h1: str, crumb: str, parents: list[tuple[str, str]] | None = None) -> None:
    title = _location_title(h1)
    seo.register(path, h1)

    def handler() -> Response:
        meta = seo.page_meta(title, f"{h1}. This page is coming soon.", path, robots=seo.robots_for(path))
        crumbs = [("Home", "/"), *(parents or []), (crumb, path)]
        return render("placeholder.html", meta=meta, h1=h1, crumbs=crumbs)

    router.add_api_route(path, handler, methods=["GET", "HEAD"], include_in_schema=False)


STATE_NAMES = sitedata.STATE_NAMES


def _state_name(state: str) -> str:
    return STATE_NAMES.get(state, state.upper())


def _location_title(base: str) -> str:
    branded = f"{base} | {seo.SITE_NAME}"
    return branded if len(html.escape(branded)) <= seo.TITLE_MAX else base


def _soon(title: str, h1: str, path: str, crumbs: list[tuple[str, str]]) -> Response:
    """A /permits/ page that has not passed its gate: 200, noindex, no content."""
    meta = seo.page_meta(title, f"{h1}. This page is coming soon.", path, robots="noindex,follow")
    return render("placeholder.html", meta=meta, h1=h1, crumbs=crumbs)


def _date(iso: str) -> str:
    return datetime.date.fromisoformat(iso).strftime("%B %-d, %Y")


def _hub_row(city, slug):
    job = sitedata.JOBS[slug]
    url = locations.job_path(city, slug) if locations.job_indexable(city, slug) else f"/start/?job={slug}&city={city.key}"
    required = city.permit_required.get(job.type_key)
    return {"job": job.label, "url": url, "edition": city.nec_edition,
            "verified": _date(city.rules_date) if city.rules_date else "",
            "permit": "Required" if (required or city.known) else ""}


def _city_row(c):
    jobs = locations.indexable_jobs(c) or [s for s in sitedata.JOBS if c.known_for(sitedata.JOBS[s].type_key)]
    return {"city": c.label, "url": sitedata.city_path(c), "edition": c.nec_edition,
            "jobs": ", ".join(sitedata.JOBS[j].label for j in jobs),
            "verified": _date(c.rules_date) if c.rules_date else ""}


def split_who(text: str) -> tuple[str, list[str]]:
    """A short lead sentence plus up to four bullets, from the city's who_may_pull text."""
    parts = [p.strip().rstrip(".;") for p in re.split(r"(?<=[.;])\s+(?=[A-Za-z])", text.strip()) if p.strip()]
    parts = [p[0].upper() + p[1:] + "." for p in parts]
    return (parts[0], parts[1:5]) if parts else ("", [])


def _robots(indexable: bool) -> str:
    return "index,follow" if indexable else "noindex,follow"


@router.api_route("/permits/", methods=["GET", "HEAD"], include_in_schema=False)
def permits_index() -> Response:
    crumbs = [("Home", "/"), ("Permits", "/permits/")]
    cities = sitedata.known_cities()
    rows = [_city_row(c) for c in cities]
    latest = max((c.rules_date for c in cities if c.rules_date), default="")
    meta = seo.page_meta(
        "Electrical Permits by City | Permit Packets",
        f"Residential electrical permit rules for {len(cities)} cities: who may pull, code edition and official sources.",
        "/permits/", robots=_robots(locations.permits_indexable()))
    data = seo.dataset("Residential electrical permit rules by city",
                       "Per city: the jobs covered, the NEC edition enforced and the date the facts were last checked against official sources.",
                       "/permits/", latest, ["electrical permit", "NEC", "EV charger", "panel upgrade"],
                       [c.label for c in cities])
    featured_guides = [
        ("/guides/cities-allowing-owner-builder-ev-charger-permits/", "Owner-Builder EV Permit Cities", "Which cities allow homeowners to pull their own EV charger permit vs. licensed contractor rules."),
        ("/guides/utility-service-upgrade-rules-pge-srp-aps-duke-pse/", "Utility Panel Upgrade Rules", "Meter-main socket approvals and service cutover rules across major electric utilities."),
        ("/guides/electrical-permit-cost-and-timeline-by-city/", "Permit Cost & Timeline by City", "Compare residential electrical permit fees, online portals and plan-check timelines."),
        ("/guides/2023-nec-and-california-electrical-code-permit-guide/", "2023 NEC & 2025 CEC Guide", "Key code rules for surge protection, outdoor disconnects and GFCI circuits."),
    ]
    return render("permits_index.html", meta=meta, jsonld=[data] if locations.permits_indexable() else [], crumbs=crumbs,
                  final_cta=True, rows=rows, states=locations.state_links(),
                  latest=_date(latest) if latest else "", featured_guides=featured_guides)


@router.api_route("/permits/{state}/", methods=["GET", "HEAD"], include_in_schema=False)
def permits_state(state: str) -> Response:
    if state not in sitedata.cities_by_state():
        raise HTTPException(404)
    name = _state_name(state)
    path = f"/permits/{state}/"
    crumbs = [("Home", "/"), ("Permits", "/permits/"), (name, path)]
    h1 = f"Electrical Permits in {name}"
    cities = sitedata.cities_by_state()[state]
    rows = [_city_row(c) for c in cities]
    latest = max((c.rules_date for c in cities if c.rules_date), default="")
    ok = locations.state_indexable(state)
    meta = seo.page_meta(
        _location_title(h1),
        f"Residential electrical permit rules for {', '.join(c.name for c in cities)} in {name}: code edition, who may pull, sources.",
        path, robots=_robots(ok))
    data = seo.dataset(f"Residential electrical permit rules in {name}",
                       f"Per {name} city: the jobs covered, the NEC edition enforced and the date last checked.",
                       path, latest, ["electrical permit", name], [c.label for c in cities])
    featured_guides = [
        ("/guides/cities-allowing-owner-builder-ev-charger-permits/", "Owner-Builder EV Permit Cities", "Which cities allow homeowners to pull their own EV charger permit vs. licensed contractor rules."),
        ("/guides/utility-service-upgrade-rules-pge-srp-aps-duke-pse/", "Utility Panel Upgrade Rules", "Meter-main socket approvals and service cutover rules across major electric utilities."),
        ("/guides/2023-nec-and-california-electrical-code-permit-guide/", "2023 NEC & 2025 CEC Guide", "Key code rules for surge protection, outdoor disconnects and GFCI circuits."),
    ]
    return render("permits_index.html", meta=meta, jsonld=[data] if ok else [], crumbs=crumbs, final_cta=True, rows=rows,
                  h1=h1, states=[], latest=_date(latest) if latest else "", featured_guides=featured_guides)


@router.api_route("/permits/{state}/{city}/", methods=["GET", "HEAD"], include_in_schema=False)
def permits_city(state: str, city: str) -> Response:
    found = sitedata.find_city(state, city)
    if found is None:
        raise HTTPException(404)
    path = sitedata.city_path(found)
    crumbs = [("Home", "/"), ("Permits", "/permits/"), (_state_name(state), f"/permits/{state}/"), (found.label, path)]
    h1 = f"Electrical Permits in {found.label}"
    rows = [_hub_row(found, slug) for slug in sitedata.JOBS
            if locations.job_indexable(found, slug) or found.known_for(sitedata.JOBS[slug].type_key)]
    verified = _date(found.rules_date) if found.rules_date else ""
    ok = locations.city_indexable(found)
    code_short = found.nec_edition.split(" (")[0] if found.nec_edition else "NEC"
    city_desc = (
        f"{found.label} electrical permits: EV chargers, panel upgrades, subpanels, generators & solar. "
        f"Who may pull, {code_short} rules & checklists."
    )
    meta = seo.page_meta(_location_title(h1), city_desc, path, robots=_robots(ok))
    data = seo.dataset(f"Residential electrical permit rules in {found.label}",
                       f"Permit requirement, who may pull it and the NEC edition for each job in {found.label}.",
                       path, found.rules_date, ["electrical permit", found.label], [found.label])
    who_lead, who_bullets = split_who(found.who_may_pull)
    city_facts: list[tuple[str, str]] = []
    if found.department:
        city_facts.append(("Reviewing department", found.department))
    if found.utility:
        city_facts.append(("Electric utility", found.utility))
    if found.nec_edition:
        city_facts.append(("Adopted code edition", found.nec_edition))
    if found.design_ambient_f is not None:
        city_facts.append(("Outdoor design temp (NEC 310.15)", f"{found.design_ambient_f}°F ({found.design_ambient_label})"))
    if found.service_raceways:
        city_facts.append(("Service raceway rules", ", ".join(found.service_raceways)))
    dept = found.department or f"{found.name}'s building department"
    submit_answer = (
        f"{found.submit_how}" + (f" Reviewing department: {found.department}." if found.department else "")
        if found.submit_how
        else f"Submit residential electrical permit applications through {dept}."
    )
    edition_answer = (
        f"{found.name} enforces the {found.nec_edition} alongside local municipal amendments."
        if found.nec_edition
        else f"Confirm the locally adopted NEC edition and municipal amendments with {dept} before filing."
    )
    city_faqs = [
        (f"Can a homeowner pull an electrical permit in {found.name}?",
         _first_sentence(found.who_may_pull) or f"Confirm owner-builder and contractor licensing rules with {dept}."),
        (f"How do I submit an electrical permit application in {found.name}?", submit_answer),
        (f"Which electrical code edition does {found.name} enforce?", edition_answer),
        (f"Which residential electrical jobs require plans in {found.name}?",
         _city_plans_answer(found, rows)),
    ]
    if found.fee_note:
        city_faqs.append((f"How are electrical permit fees calculated in {found.name}?", found.fee_note))
    same_state = [c for c in sitedata.cities_by_state().get(state, []) if c.key != found.key]
    same_state.sort(key=lambda c: (not bool(c.rules_date), c.name))
    nearby_cities = [(c.label, sitedata.city_path(c)) for c in same_state[:6]]
    city_jsonld = [data, seo.faq(city_faqs)] if ok else []
    return render("permits_city.html", meta=meta, jsonld=city_jsonld, crumbs=crumbs, final_cta=True, rows=rows,
                  city=found, filing=filing_line(found), h1=h1, verified=verified, who_lead=who_lead, who_bullets=who_bullets,
                  city_facts=city_facts, city_faqs=city_faqs, guarantee=content.GUARANTEE,
                  nearby_cities=nearby_cities, state_name=_state_name(state), state_path=f"/permits/{state}/")


NOTE_WORDS = 170


def _city_plans_answer(found, rows) -> str:
    """Plans are named only for jobs the city does not let single-family installs skip them for."""
    no_plan = {sitedata.JOBS[s].label for s in sitedata.JOBS if sitedata.JOBS[s].type_key in found.no_plan_jobs}
    needs = [r["job"].lower() for r in rows if r["job"] not in no_plan]
    text = f"{found.label} requires electrical permits for {', '.join(r['job'].lower() for r in rows)}."
    if needs:
        text += f" Supporting plans (site plan, single-line diagram, load calculation and cut sheets) apply to {', '.join(needs)}."
    for s in sitedata.JOBS.values():
        if s.type_key in found.no_plan_jobs and s.label in {r["job"] for r in rows}:
            text += f" Single-family {job_phrase(s.type_key)} installs qualify for a no-plan Simple Permit."
    return text


def _first_sentence(text: str) -> str:
    match = re.match(r"(.+?[.!?])(\s|$)", text.strip())
    return match.group(1) if match else text.strip()


def _job_view(found, slug: str) -> dict:
    """Everything a city x job page says, taken from the city module. Nothing here is written by hand per city."""
    job = sitedata.JOBS[slug]
    checklist = found.checklist_for(job.type_key)
    own = found.known_for(job.type_key)
    labels = {"always": "", "disconnect": "If the work includes a disconnect: ", "trench": "If the run is trenched: ",
              "indoor": "For an indoor installation: ", "outdoor": "For an outdoor installation: "}
    notes, used = [], 0
    for n in checklist.notes:  # as many of the city's notes as fit a page of about 800 words; the sources hold the rest
        text = labels.get(n.when, f"If {n.when}: ") + n.text
        if used + len(text.split()) > NOTE_WORDS and notes:
            continue
        notes.append(text)
        used += len(text.split())
    more_notes = len(checklist.notes) - len(notes)
    reviewer = [r.item for r in checklist.items]
    no_plan_url = found.no_plan_jobs.get(job.type_key, "")
    dept = found.department or f"{found.name}'s building department"
    if no_plan_url:  # single-family installs need no plans here: do not call for plans in the answer
        apply_answer = f"Single-family {job_phrase(job.type_key)} installs qualify for a no-plan Simple Permit in {found.name}."
    elif found.submit_how:
        apply_answer = found.submit_how
    else:
        apply_answer = f"Submit your {job_phrase(job.type_key)} permit application through {dept}."
    who_first = _first_sentence(found.who_may_pull)
    who_faq_answer = f"{filing_line(found)} {who_first}".strip() if who_first else filing_line(found)
    code_faq_answer = (
        f"{found.nec_edition}, with the city's local amendments."
        if found.nec_edition
        else f"Confirm the locally adopted NEC edition and municipal amendments with {dept}."
    )
    faqs = [
        (f"Do I need a permit for {job_phrase(job.type_key, article=True)} in {found.name}?",
         found.permit_notes.get(job.type_key) or f"{found.label} requires an electrical permit for {job_phrase(job.type_key, article=True)}."),
        (f"Who can pull the {job_phrase(job.type_key)} permit in {found.name}?", who_faq_answer),
        (f"Where do I apply in {found.name}?",
         apply_answer + (f" Portal: {found.portal_url}." if found.portal_url else "") + (f" Department: {found.department}." if found.department else "")),
        (f"Which electrical code does {found.name} enforce?", code_faq_answer),
    ]
    if found.fee_note:
        faqs.append((f"What does the permit cost in {found.name}?", found.fee_note))
    if no_plan_url:
        faqs.append((f"What does {found.name} ask to see with {job_phrase(job.type_key, article=True)} permit?",
                     apply_answer + " Larger installs, such as multi-family, follow the plan checklist above."))
    else:
        faqs.append((f"What does {found.name} ask to see with {job_phrase(job.type_key, article=True)} permit?",
                     "; ".join(item.split(" (")[0] for item in reviewer[:3]) + ", among other items listed above."))
    engineering_rows: list[tuple[str, str]] = []
    if found.nec_edition:
        engineering_rows.append(("Adopted electrical code", found.nec_edition))
    if found.utility:
        engineering_rows.append(("Electric utility", found.utility))
    if found.design_ambient_f is not None:
        ambient_c = round((found.design_ambient_f - 32) * 5 / 9)
        engineering_rows.append((
            "Outdoor design temperature (NEC 310.15)",
            f"{found.design_ambient_f}°F ({ambient_c}°C) — {found.design_ambient_label}",
        ))
    if found.max_meter_to_main_ft is not None:
        engineering_rows.append(("Max meter-to-main disconnect distance", f"{found.max_meter_to_main_ft} ft"))
    if found.service_raceways:
        engineering_rows.append(("Allowed above-ground service raceways", ", ".join(found.service_raceways)))
    if found.min_service_raceway:
        engineering_rows.append(("Minimum service raceway trade size", found.min_service_raceway))
    if found.pvc_underground_only:
        engineering_rows.append(("PVC conduit rule", "Underground or concrete-encased only; metal raceway above ground"))
    if not found.cable_outdoors:
        engineering_rows.append(("Outdoor 240V wiring method", "Raceway required outdoors (exposed cable prohibited)"))
    if found.approved_meter_mains:
        sample_models = ", ".join(found.approved_meter_mains[:3])
        extra = len(found.approved_meter_mains) - 3
        suffix = f" (+ {extra} more utility-approved models checked in generator)" if extra > 0 else ""
        engineering_rows.append(("Utility-approved meter-mains", sample_models + suffix))

    sibling_jobs = [
        (locations.job_path(found, s), sitedata.JOBS[s].label)
        for s in sitedata.JOBS
        if s != slug and locations.job_indexable(found, s)
    ]

    return {"filing": filing_line(found), "no_plan_url": no_plan_url, "job_text": job_phrase(job.type_key),
            "job": job, "checklist": checklist, "own_checklist": own, "notes": notes, "more_notes": more_notes,
            "faqs": faqs, "engineering_rows": engineering_rows, "sibling_jobs": sibling_jobs}


@router.api_route("/permits/{state}/{city}/{job}/", methods=["GET", "HEAD"], include_in_schema=False)
def permits_job(state: str, city: str, job: str) -> Response:
    found = sitedata.find_city(state, city)
    if found is None or job not in sitedata.JOBS:
        raise HTTPException(404)
    label = sitedata.JOBS[job].label
    h1 = f"{label} Permit in {found.label}"
    path = locations.job_path(found, job)
    crumbs = [("Home", "/"), ("Permits", "/permits/"), (_state_name(state), f"/permits/{state}/"),
              (found.label, sitedata.city_path(found)), (label, path)]
    if not locations.job_indexable(found, job):
        return _soon(f"{label} Permit: {found.label} | {seo.SITE_NAME}", h1, path, crumbs)
    view = _job_view(found, job)
    meta = seo.page_meta(
        _location_title(f"{label} Permit in {found.label}"),
        f"{label} permit in {found.label}: who may pull it, the {found.nec_edition.split(' (')[0] or 'NEC'} edition, what the city asks for."
        + (f" Checked {_date(found.rules_date)}." if found.rules_date else ""),
        path, robots="index,follow")
    service_schema = seo.service(f"{label} Permit Packet in {found.label}", found.label, seo.tier_offers())
    return render("permits_job.html", meta=meta, jsonld=[seo.faq(view["faqs"]), service_schema], crumbs=crumbs, final_cta=True,
                  city=found, h1=h1, verified=_date(found.rules_date) if found.rules_date else "",
                  city_path=sitedata.city_path(found), cta_href=f"/start/?job={job}&city={found.key}",
                  guarantee=content.GUARANTEE, **view)


# ---- Legal and support pages ----

LEGAL = (
    ("/terms/", "terms.html", "Terms", "Terms | Permit Packets",
     "Terms for using Permit Packets, an automated drafting and NEC calculation tool provided by Lilos Growth."),
    ("/privacy/", "privacy.html", "Privacy Policy", "Privacy | Permit Packets",
     "What Permit Packets collects, why, and which service providers it uses."),
    ("/refund/", "refund.html", "Refund Policy", "Refund Policy | Permit Packets",
     "Full refund before you download your clean packet. How refunds work for Permit Packets."),
)
for _path, _template, _name, _title, _description in LEGAL:
    seo.register(_path, _name, indexable=True, lastmod=content_dates.date_for(_path, CONTENT_DATE))

    def _legal(_path=_path, _template=_template, _name=_name, _title=_title, _description=_description) -> Response:
        return render(_template, meta=seo.page_meta(_title, _description, _path, robots=seo.robots_for(_path)),
                      crumbs=[("Home", "/"), (_name, _path)])

    router.add_api_route(_path, _legal, methods=["GET", "HEAD"], include_in_schema=False)


@router.api_route("/find-order/", methods=["GET", "HEAD"], include_in_schema=False)
def find_order_page() -> Response:
    meta = seo.page_meta("Find my order | Permit Packets", "Get your Permit Packets order links by email.",
                         "/find-order/", robots="noindex")
    return render("find-order.html", meta=meta)


from permit_packets import wave2  # noqa: E402,F401  (calculators, document guides, comparisons)
from permit_packets import guides  # noqa: E402,F401  (guides, A vs B comparisons, best-of listicles, DIY tips)

# ---- robots, sitemaps, llms.txt ----

GOOGLE_VERIFICATION_FILE = "google405b3c22f036058e.html"


@router.api_route(f"/{GOOGLE_VERIFICATION_FILE}", methods=["GET", "HEAD"], include_in_schema=False)
def google_verification() -> Response:
    """Search Console ownership file. Not registered in seo.PAGES, so it stays out of the sitemaps and llms.txt."""
    return HTMLResponse(f"google-site-verification: {GOOGLE_VERIFICATION_FILE}", headers={"Cache-Control": "public, max-age=3600"})


@router.api_route("/robots.txt", methods=["GET", "HEAD"], include_in_schema=False)
def robots() -> Response:
    return PlainTextResponse(seo.robots_txt(), headers={"Cache-Control": "public, max-age=3600"})


def _xml(body: str) -> Response:
    return Response(body, media_type="application/xml", headers={"Cache-Control": "public, max-age=3600"})


@router.api_route("/sitemap.xml", methods=["GET", "HEAD"], include_in_schema=False)
def sitemap_index() -> Response:
    return _xml(seo.sitemap_index())


@router.api_route("/sitemap-pages.xml", methods=["GET", "HEAD"], include_in_schema=False)
def sitemap_pages() -> Response:
    return _xml(seo.sitemap_pages())


@router.api_route("/sitemap-locations.xml", methods=["GET", "HEAD"], include_in_schema=False)
def sitemap_locations() -> Response:
    return _xml(seo.sitemap_locations())


@router.api_route("/sitemap-guides.xml", methods=["GET", "HEAD"], include_in_schema=False)
def sitemap_guides() -> Response:
    return _xml(seo.sitemap_guides())


@router.api_route("/llms.txt", methods=["GET", "HEAD"], include_in_schema=False)
def llms() -> Response:
    return PlainTextResponse(seo.llms_txt(), headers={"Cache-Control": "public, max-age=3600"})


@router.api_route("/llms-full.txt", methods=["GET", "HEAD"], include_in_schema=False)
def llms_full() -> Response:
    return PlainTextResponse(seo.llms_full_txt(), headers={"Cache-Control": "public, max-age=3600"})
