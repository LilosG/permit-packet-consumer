"""Verified state-level electrical code baselines for all 50 US states + DC (Layer 1).

States with a mandatory statewide residential electrical code use adoption_scope="statewide"
so unmapped addresses and thin city modules inherit accurate baseline code metadata without
claiming city-level verification (known stays False). Home-rule / local-adoption states use
adoption_scope="home_rule" and never fabricate a statewide NEC edition.

Baseline checked against NFPA / IAEI state adoption tables on 2026-12-03.
"""
from __future__ import annotations

from dataclasses import dataclass

from permit_packets.jurisdictions import Note


@dataclass(frozen=True)
class StateBase:
    code: str
    name: str
    adoption_scope: str  # "statewide" or "home_rule"
    code_name: str
    nec_edition: str  # empty string for home-rule states without a statewide residential mandate
    effective_date: str  # ISO date YYYY-MM-DD or "" for home-rule
    code_note: str
    authority: str
    source_url: str
    amendments: tuple[Note, ...] = ()


def _sw(code: str, name: str, code_name: str, nec_edition: str, effective_date: str,
        authority: str, source_url: str, code_note: str = "", amendments: tuple[Note, ...] = ()) -> StateBase:
    note = code_note or (
        f"{name} enforces the {nec_edition} statewide (effective {effective_date}); "
        "confirm any local city amendments with the AHJ."
    )
    return StateBase(
        code=code, name=name, adoption_scope="statewide", code_name=code_name,
        nec_edition=nec_edition, effective_date=effective_date, code_note=note,
        authority=authority, source_url=source_url, amendments=amendments,
    )


def _hr(code: str, name: str, authority: str, source_url: str, code_note: str) -> StateBase:
    return StateBase(
        code=code, name=name, adoption_scope="home_rule", code_name="NEC",
        nec_edition="", effective_date="", code_note=code_note,
        authority=authority, source_url=source_url,
    )


STATE_BASE: dict[str, StateBase] = {
    "AL": _sw("AL", "Alabama", "NEC", "2020 NEC", "2022-07-01",
              "Alabama Division of Construction Management", "https://dcm.alabama.gov/",
              "Alabama adopts the 2020 NEC through the Division of Construction Management; local cities may adopt newer editions."),
    "AK": _sw("AK", "Alaska", "NEC", "2020 NEC", "2020-04-16",
              "Alaska Department of Labor and Workforce Development", "https://labor.alaska.gov/lss/mihome.htm"),
    "AZ": _hr("AZ", "Arizona", "Local Arizona municipal building department", "https://roc.az.gov/",
              "Arizona is a local-adoption state; each city or county adopts its own NEC edition and local amendments."),
    "AR": _sw("AR", "Arkansas", "NEC", "2026 NEC", "2026-09-03",
              "Arkansas Board of Electrical Examiners", "https://www.labor.arkansas.gov/licensing/board-of-electrical-examiners/"),
    "CA": _sw("CA", "California", "CEC", "2025 CEC (2023 NEC)", "2026-01-01",
              "California Building Standards Commission (CBSC)", "https://www.dgs.ca.gov/BSC/Codes",
              "California enforces the 2025 California Electrical Code (Title 24, Part 3, based on 2023 NEC) statewide, plus local municipal amendments.",
              amendments=(
                  Note("always", "California: permit work over $1,000 can trigger smoke and CO alarm requirements. Confirm with the city."),
              )),
    "CO": _sw("CO", "Colorado", "NEC", "2026 NEC", "2026-08-01",
              "Colorado State Electrical Board (DORA)", "https://dpo.colorado.gov/Electrical",
              "Colorado enforces the 2026 NEC statewide through the State Electrical Board (effective Aug 1, 2026); home-rule cities may set local amendments."),
    "CT": _sw("CT", "Connecticut", "NEC", "2020 NEC", "2022-10-01",
              "Connecticut Office of the State Building Inspector", "https://portal.ct.gov/das/office-of-state-building-inspector"),
    "DE": _sw("DE", "Delaware", "NEC", "2023 NEC", "2026-01-01",
              "Delaware Board of Electrical Examiners", "https://dpr.delaware.gov/boards/electrician/"),
    "DC": _sw("DC", "District of Columbia", "DC Electrical Code", "2014 NEC (DC Amendments)", "2020-05-29",
              "DC Department of Buildings (DOB)", "https://dob.dc.gov/"),
    "FL": _sw("FL", "Florida", "FBC / NEC", "2020 NEC (FBC 8th Ed.)", "2023-12-31",
              "Florida Building Commission", "https://floridabuilding.org/",
              "Florida enforces the Florida Building Code 8th Edition (adopting 2020 NEC) statewide, with local municipal submittal rules."),
    "GA": _sw("GA", "Georgia", "NEC", "2023 NEC", "2025-01-01",
              "Georgia Department of Community Affairs (DCA)", "https://dca.georgia.gov/local-government-assistance/construction-codes-industrialized-buildings/construction-codes"),
    "HI": _sw("HI", "Hawaii", "NEC", "2020 NEC", "2023-03-14",
              "Hawaii State Building Code Council", "https://ags.hawaii.gov/bcc/"),
    "ID": _sw("ID", "Idaho", "NEC", "2023 NEC", "2023-07-01",
              "Idaho Division of Occupational and Professional Licenses (DOPL)", "https://dopl.idaho.gov/ele/"),
    "IL": _hr("IL", "Illinois", "Local Illinois municipal building department", "https://www.illinois.gov/",
              "Illinois has no single statewide residential electrical code; municipalities adopt local editions (e.g., Chicago Electrical Code or 2020/2023 NEC)."),
    "IN": _sw("IN", "Indiana", "IRC / NEC", "2017 NEC (2018 IRC Residential)", "2019-12-26",
              "Indiana Department of Homeland Security (IDHS)", "https://www.in.gov/dhs/fire-and-building-safety/"),
    "IA": _sw("IA", "Iowa", "NEC", "2023 NEC", "2025-07-01",
              "Iowa Electrical Examining Board", "https://dial.iowa.gov/licenses/building/electrical"),
    "KS": _hr("KS", "Kansas", "Local Kansas municipal building department", "https://firemarshal.ks.gov/",
              "Kansas has no statewide residential electrical code; local cities and counties adopt their own NEC edition."),
    "KY": _sw("KY", "Kentucky", "NEC", "2023 NEC", "2025-01-01",
              "Kentucky Department of Housing, Buildings and Construction", "https://dhbc.ky.gov/"),
    "LA": _sw("LA", "Louisiana", "LSUCC / NEC", "2020 NEC", "2023-01-01",
              "Louisiana State Uniform Construction Code Council", "https://lsuccc.dps.louisiana.gov/"),
    "ME": _sw("ME", "Maine", "NEC", "2026 NEC", "2026-07-01",
              "Maine Electricians' Examining Board", "https://www.maine.gov/pfr/professionallicensing/professions/electricians-examining-board"),
    "MD": _sw("MD", "Maryland", "NEC", "2020 NEC", "2025-07-01",
              "Maryland Department of Labor", "https://www.labor.maryland.gov/license/elec/"),
    "MA": _sw("MA", "Massachusetts", "MEC", "2026 MEC (527 CMR 12.00)", "2026-04-24",
              "Massachusetts Board of Fire Prevention Regulations", "https://www.mass.gov/orgs/board-of-fire-prevention-regulations",
              "Massachusetts enforces the 2026 Massachusetts Electrical Code (527 CMR 12.00, based on 2026 NEC) statewide."),
    "MI": _sw("MI", "Michigan", "MRC / NEC", "2023 NEC (Residential 2014/2023 Transition)", "2024-03-12",
              "Michigan Bureau of Construction Codes (LARA)", "https://www.michigan.gov/lara/bureau-list/bcc"),
    "MN": _sw("MN", "Minnesota", "NEC", "2026 NEC", "2026-08-17",
              "Minnesota Department of Labor and Industry (DLI)", "https://www.dli.mn.gov/business/electrical-contractors"),
    "MS": _hr("MS", "Mississippi", "Local Mississippi municipal building department", "https://www.msboc.us/",
              "Mississippi leaves electrical code adoption to local cities and counties; confirm the adopted NEC edition locally."),
    "MO": _hr("MO", "Missouri", "Local Missouri municipal building department", "https://pr.mo.gov/electrical.asp",
              "Missouri has no statewide residential electrical code; local cities and counties adopt their own NEC edition."),
    "MT": _sw("MT", "Montana", "NEC", "2020 NEC", "2022-06-10",
              "Montana Department of Labor & Industry", "https://bsd.dli.mt.gov/building-codes-permits/"),
    "NE": _sw("NE", "Nebraska", "NEC", "2023 NEC", "2024-08-01",
              "Nebraska State Electrical Division", "https://electrical.nebraska.gov/"),
    "NV": _hr("NV", "Nevada", "Local Nevada municipal building department", "https://www.nvcontractorsboard.com/",
              "Nevada residential electrical codes are adopted at the city/county level (Southern Nevada follows the Southern Nevada NEC Amendments)."),
    "NH": _sw("NH", "New Hampshire", "NEC", "2023 NEC", "2025-07-01",
              "New Hampshire Office of Professional Licensure and Certification", "https://www.oplc.nh.gov/electricians-board"),
    "NJ": _sw("NJ", "New Jersey", "NJ UCC", "2023 NEC (NJ UCC)", "2026-08-17",
              "New Jersey Department of Community Affairs (DCA)", "https://www.nj.gov/dca/codes/"),
    "NM": _sw("NM", "New Mexico", "NMEC / NEC", "2020 NEC", "2023-03-28",
              "New Mexico Construction Industries Division (CID)", "https://www.rld.nm.gov/construction-industries/"),
    "NY": _sw("NY", "New York", "RCNYS / NEC", "2023 NEC (Outside NYC)", "2025-12-31",
              "New York Department of State", "https://dos.ny.gov/building-standards-and-codes",
              "New York State enforces the 2023 NEC statewide outside NYC (effective Dec 31, 2025); New York City enforces the separate NYC Electrical Code."),
    "NC": _sw("NC", "North Carolina", "NC Electrical Code", "2020 NEC (NC Amendments)", "2021-11-01",
              "North Carolina Office of State Fire Marshal (OSFM)", "https://www.ncosfm.gov/codes"),
    "ND": _sw("ND", "North Dakota", "NEC", "2026 NEC", "2026-07-01",
              "North Dakota State Electrical Board", "https://www.ndseb.com/"),
    "OH": _sw("OH", "Ohio", "RCO / NEC", "2023 NEC (RCO Amendments)", "2024-04-15",
              "Ohio Board of Building Standards", "https://com.ohio.gov/divisions-and-programs/industrial-compliance/boards/board-of-building-standards"),
    "OK": _sw("OK", "Oklahoma", "NEC", "2023 NEC", "2024-09-14",
              "Oklahoma Uniform Building Code Commission (OUBCC)", "https://oklahoma.gov/oubcc.html"),
    "OR": _sw("OR", "Oregon", "OESC", "2026 OESC (2026 NEC)", "2026-10-01",
              "Oregon Building Codes Division (BCD)", "https://www.oregon.gov/bcd/codes-stand/pages/electrical.aspx"),
    "PA": _sw("PA", "Pennsylvania", "PA UCC / NEC", "2020 NEC", "2026-01-01",
              "Pennsylvania Department of Labor & Industry", "https://www.pa.gov/agencies/dli/programs-services/ucc.html"),
    "RI": _sw("RI", "Rhode Island", "NEC", "2023 NEC", "2025-12-01",
              "Rhode Island State Building Code Commission", "https://risbc.ri.gov/"),
    "SC": _sw("SC", "South Carolina", "NEC", "2020 NEC (2023 NEC eff. 2027-01-01)", "2023-01-01",
              "South Carolina Building Codes Council", "https://llr.sc.gov/bcc/"),
    "SD": _sw("SD", "South Dakota", "NEC", "2023 NEC", "2024-11-12",
              "South Dakota Electrical Commission", "https://dlr.sd.gov/electrical/"),
    "TN": _sw("TN", "Tennessee", "NEC", "2017 NEC (Exempt Cities Vary)", "2018-10-01",
              "Tennessee Department of Commerce & Insurance", "https://www.tn.gov/commerce/fire/permits-licensing/fire-electrical-permits.html",
              "Tennessee enforces the 2017 NEC statewide via the State Fire Marshal, while exempt cities (such as Metro Nashville) adopt newer local editions."),
    "TX": _sw("TX", "Texas", "NEC", "2026 NEC", "2026-09-01",
              "Texas Department of Licensing and Regulation (TDLR)", "https://www.tdlr.texas.gov/electricians/elec.htm",
              "Texas enforces the 2026 NEC statewide via TDLR (effective Sept 1, 2026); home-rule cities may adopt local amendments."),
    "UT": _sw("UT", "Utah", "NEC", "2023 NEC", "2025-01-01",
              "Utah Division of Professional Licensing (DOPL)", "https://dopl.utah.gov/"),
    "VT": _sw("VT", "Vermont", "NEC", "2020 NEC", "2023-01-01",
              "Vermont Division of Fire Safety", "https://firesafety.vermont.gov/"),
    "VA": _sw("VA", "Virginia", "USBC / NEC", "2020 NEC", "2024-01-18",
              "Virginia Department of Housing and Community Development (DHCD)", "https://www.dhcd.virginia.gov/usbc"),
    "WA": _sw("WA", "Washington", "NEC / WAC 296-46B", "2023 NEC", "2024-04-01",
              "Washington State Department of Labor & Industries (L&I)", "https://lni.wa.gov/licensing-permits/electrical/electrical-permits-fees-and-inspections/",
              "Washington enforces the 2023 NEC with WAC 296-46B state amendments statewide; cities like Seattle, Bellevue, and Tacoma administer local permits."),
    "WV": _sw("WV", "West Virginia", "NEC", "2020 NEC", "2022-08-01",
              "West Virginia Office of the State Fire Marshal", "https://firemarshal.wv.gov/"),
    "WI": _sw("WI", "Wisconsin", "SPS 316 / NEC", "2023 NEC", "2026-09-01",
              "Wisconsin Department of Safety and Professional Services (DSPS)", "https://dsps.wi.gov/Pages/Programs/Electrical/Default.aspx"),
    "WY": _sw("WY", "Wyoming", "NEC", "2026 NEC", "2026-07-01",
              "Wyoming Department of Fire Prevention and Electrical Safety", "https://wsfm.wyo.gov/"),
}


def state_base(state: str | None) -> StateBase | None:
    if not state:
        return None
    return STATE_BASE.get(state.strip().upper())
