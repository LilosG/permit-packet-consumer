"""Layer 1 StateBase (all 50 states + DC) and Layer 3 compliance_matrix integrity tests."""
from permit_packets.jurisdictions import KNOWN, jurisdiction_for
from permit_packets.jurisdictions.states import STATE_BASE, state_base
from tools.compliance_matrix import audit_all

ALL_US_STATES_AND_DC = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL", "GA", "HI", "ID", "IL", "IN",
    "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH",
    "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT",
    "VT", "VA", "WA", "WV", "WI", "WY",
}


def test_all_50_states_and_dc_have_a_verified_state_base():
    assert set(STATE_BASE) == ALL_US_STATES_AND_DC
    for code, sb in STATE_BASE.items():
        assert sb.code == code
        assert sb.adoption_scope in {"statewide", "home_rule"}
        assert sb.source_url.startswith("https://"), f"{code} missing official source_url"
        if sb.adoption_scope == "statewide":
            assert sb.nec_edition and sb.effective_date, f"Statewide state {code} missing edition/effective_date"
        else:
            assert sb.nec_edition == "", f"Home-rule state {code} must not fabricate a statewide nec_edition"


def test_unknown_city_in_statewide_state_inherits_state_base_without_claiming_known():
    tx_unmapped = jurisdiction_for("Round Rock", "TX")
    assert tx_unmapped.known is False
    assert tx_unmapped.nec_edition == STATE_BASE["TX"].nec_edition
    assert "2026 NEC" in tx_unmapped.code_note

    ca_unmapped = jurisdiction_for("Carlsbad", "CA")
    assert ca_unmapped.known is False
    assert ca_unmapped.code_name == "CEC"
    assert state_base("CA").amendments[0] in ca_unmapped.checklist_for("ev_charger").notes

    az_unmapped = jurisdiction_for("Yuma", "AZ")
    assert az_unmapped.known is False
    assert az_unmapped.nec_edition == ""


def test_compliance_matrix_audits_all_registered_cities():
    audits = audit_all()
    unique_keys = {j.key for j in KNOWN.values()}
    assert {a.key for a in audits} == unique_keys
    assert all(a.tier in (1, 2, 3) for a in audits)
    assert all(a.has_state_base for a in audits)
