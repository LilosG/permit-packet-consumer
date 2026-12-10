"""Dwelling load calculation by the NEC optional method (220.82; 120.82 in the 2026 NEC).

Any permit that adds load to a home can use this: pass the new load as `added_loads`, each with its kind.
220.82 has only two parts, so a new load joins one of them: a new appliance (hot tub, range, sauna, an EV charger
under the 2020 and 2023 NEC) is a general load under 220.82(B) at 100% of the first 10 kVA and 40% of the rest, and
new air conditioning or a heat pump goes to 220.82(C), where only the larger of heating and cooling counts. The 2026
NEC takes EV supply equipment out of the general loads and adds it at 100% of nameplate (120.82(D)).

The 2026 NEC moved Article 220 to Article 120 and changed the optional method: general lighting at 2 VA per sq ft
instead of 3, and the first 8 kVA at 100% instead of 10 kVA (120.82(B)). Pass the city's edition year.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

GENERAL_VA_PER_SQ_FT = 3
GENERAL_VA_PER_SQ_FT_2026 = 2  # 2026 NEC 120.82(B)
SMALL_APPLIANCE_CIRCUIT_VA = 1500
LAUNDRY_CIRCUIT_VA = 1500
FULL_DEMAND_VA = 10000
FULL_DEMAND_VA_2026 = 8000  # 2026 NEC 120.82(B)
REMAINDER_DEMAND = 0.4
# NEC 220.82(C): electric space heating less than four separately controlled units at 65%, four or more at 40%,
# a heat pump's supplemental heat at 65%. A heat pump compressor, and any heat that is not one of these, at 100%.
HeatingType = Literal["full", "resistance_1_3", "resistance_4_plus"]
HEATING_FACTOR = {"full": 1.0, "resistance_1_3": 0.65, "resistance_4_plus": 0.40}
SUPPLEMENTAL_HEAT_FACTOR = 0.65
MIN_SERVICE_AMPS = 100  # 220.82(A): a service or feeder of 100 A or more


@dataclass(frozen=True)
class HomeLoads:
    """Nameplate VA. Enter 0 for anything gas or not in the home."""
    square_feet: int
    small_appliance_circuits: int = 2
    laundry_circuits: int = 1
    range_va: int = 0
    cooktop_va: int = 0
    oven_va: int = 0
    dryer_va: int = 0
    water_heater_va: int = 0
    dishwasher_va: int = 0
    disposal_va: int = 0
    microwave_va: int = 0
    hot_tub_or_pool_va: int = 0
    other_va: int = 0
    heating_va: int = 0
    cooling_va: int = 0
    heating_type: HeatingType = "full"
    supplemental_va: int = 0  # a heat pump's backup (supplemental) electric heat
    heat_lockout: bool = False  # the controls keep the compressor and the supplemental heat from running together


def heating_demand(home: HomeLoads) -> tuple[float, str]:
    """The heating VA 220.82(C) compares with cooling, and how it was figured."""
    heat, supplemental = home.heating_va, home.supplemental_va
    if supplemental:
        backup = supplemental * SUPPLEMENTAL_HEAT_FACTOR
        if home.heat_lockout:
            return max(heat, backup), (f"Larger of heat pump {heat:,.0f} VA at 100% and backup heat "
                                       f"{supplemental:,.0f} VA x 65% (compressor locked out)")
        return heat + backup, f"Heat pump {heat:,.0f} VA at 100% + backup heat {supplemental:,.0f} VA x 65%"
    factor = HEATING_FACTOR[home.heating_type]
    if factor == 1.0:
        return heat, "100% of nameplate"
    units = "fewer than 4" if home.heating_type == "resistance_1_3" else "4 or more"
    return heat * factor, f"Space heat {heat:,.0f} VA x {factor:.0%} ({units} separately controlled units)"


# What a new load is, which decides where 220.82 counts it.
# "separate" is a load a city has counted outside 220.82, at the VA given.
LoadKind = Literal["general", "ev_charger", "cooling", "heat_pump", "separate"]


@dataclass(frozen=True)
class LoadLine:
    label: str
    basis: str
    va: float
    kind: LoadKind = "general"


@dataclass(frozen=True)
class LoadCalculation:
    lines: list[LoadLine]
    subtotal_va: float
    first_va: float
    remainder_va: float
    demand_va: float
    hvac_label: str
    hvac_va: float
    added_loads: list[LoadLine] = field(default_factory=list)  # counted outside 220.82(B)/(C): 2026 EVSE (120.82(D)) or a city rule
    total_va: float = 0
    computed_amps: float = 0
    service_amps: int = 0
    hvac_basis: str = "100% of nameplate"
    first_tier_va: int = FULL_DEMAND_VA
    article: str = "220"  # 120 under the 2026 NEC

    @property
    def method_applies(self) -> bool:
        """220.82 is for a dwelling whose service or feeder is rated 100 A or more (220.82(A))."""
        return self.service_amps >= MIN_SERVICE_AMPS

    @property
    def spare_amps(self) -> float:
        return self.service_amps - self.computed_amps

    @property
    def percent_of_service(self) -> float:
        return self.computed_amps / self.service_amps * 100


def new_load(label: str, basis: str, va: float, kind: LoadKind, edition: int | None) -> LoadLine:
    """A listed new load. Under the 2026 NEC an EV charger is added at 100% (120.82(D)), and the basis says so."""
    if kind == "ev_charger" and (edition or 0) >= 2026:
        basis = f"{basis}, 100% (120.82(D))"
    return LoadLine(label, basis, va, kind)


def _with_new(basis: str, new: list[LoadLine], existing: float | None = None) -> str:
    """The 220.82(C) basis with the new units listed, all at 100% of nameplate."""
    added = " + ".join(f"new {load.label.removesuffix(' (new)').lower()} {load.va:,.0f} VA" for load in new)
    if existing is None:
        return f"{basis} + {added} at 100%"
    return f"{existing:,.0f} VA existing + {added}, 100% of nameplate" if existing else f"{added}, 100% of nameplate"


def calculate_load(
    home: HomeLoads,
    *,
    service_amps: int,
    added_loads: list[LoadLine] | None = None,
    volts: int = 240,
    edition: int | None = None,
) -> LoadCalculation:
    added = list(added_loads or [])
    nec_2026 = (edition or 0) >= 2026
    per_sq_ft = GENERAL_VA_PER_SQ_FT_2026 if nec_2026 else GENERAL_VA_PER_SQ_FT
    first_tier = FULL_DEMAND_VA_2026 if nec_2026 else FULL_DEMAND_VA
    lines = [
        LoadLine("General lighting", f"{home.square_feet:,} sq ft x {per_sq_ft} VA",
                 home.square_feet * per_sq_ft),
        LoadLine("Small appliance circuits", f"{home.small_appliance_circuits} x 1,500 VA",
                 home.small_appliance_circuits * SMALL_APPLIANCE_CIRCUIT_VA),
        LoadLine("Laundry circuit", f"{home.laundry_circuits} x 1,500 VA",
                 home.laundry_circuits * LAUNDRY_CIRCUIT_VA),
    ]
    appliances = (
        ("Range", home.range_va), ("Cooktop", home.cooktop_va), ("Oven", home.oven_va),
        ("Dryer", home.dryer_va), ("Water heater", home.water_heater_va),
        ("Dishwasher", home.dishwasher_va), ("Disposal", home.disposal_va),
        ("Microwave", home.microwave_va), ("Hot tub or pool", home.hot_tub_or_pool_va),
        ("Other fixed loads", home.other_va),
    )
    lines += [LoadLine(label, "Nameplate", va) for label, va in appliances if va]
    # 220.82(B): a new appliance is one more general load. Under the 2026 NEC an EV charger is not (120.82(D)).
    separate = [load for load in added if load.kind == "separate" or (load.kind == "ev_charger" and nec_2026)]
    lines += [load for load in added if load.kind == "general" or (load.kind == "ev_charger" and not nec_2026)]

    subtotal = sum(line.va for line in lines)
    first = min(subtotal, first_tier)
    remainder = (subtotal - first) * REMAINDER_DEMAND
    demand = first + remainder
    # 220.82(C): only the larger of the cooling and the heating selections counts. New air conditioning adds to
    # cooling at 100%; a new heat pump's compressor runs for either, so it adds to both at 100% (220.82(C)(1), (2)).
    new_cooling = [load for load in added if load.kind in ("cooling", "heat_pump")]
    new_heat = [load for load in added if load.kind == "heat_pump"]
    heating, heating_basis = heating_demand(home)
    heating += sum(load.va for load in new_heat)
    if new_heat:
        heating_basis = _with_new(heating_basis, new_heat)
    cooling = home.cooling_va + sum(load.va for load in new_cooling)
    cooling_basis = _with_new("100% of nameplate", new_cooling, existing=home.cooling_va) if new_cooling \
        else "100% of nameplate"
    cooling_larger = cooling >= heating
    hvac_label = "Air conditioning" if cooling_larger else "Heating"
    hvac = cooling if cooling_larger else heating
    hvac_basis = cooling_basis if cooling_larger else heating_basis
    total = demand + hvac + sum(load.va for load in separate)
    return LoadCalculation(
        lines=lines,
        subtotal_va=subtotal,
        first_va=first,
        remainder_va=remainder,
        demand_va=demand,
        hvac_label=hvac_label,
        hvac_va=hvac,
        added_loads=separate,
        total_va=total,
        computed_amps=total / volts,
        service_amps=service_amps,
        hvac_basis=hvac_basis,
        first_tier_va=first_tier,
        article="120" if nec_2026 else "220",
    )


def new_load_method(load: "LoadCalculation", what: str) -> str:
    """How the load page says the new loads were counted, for the method line under its title."""
    a = load.article
    text = (f"{what} counted as {a}.82 directs: appliances with the general loads ({a}.82(B)), "
            f"air conditioning and heat pumps with heating and cooling ({a}.82(C))")
    if any(line.kind == "ev_charger" for line in load.added_loads):
        text += ", EV chargers at 100% of nameplate (120.82(D))"
    elif a == "220" and any(line.kind == "ev_charger" for line in load.lines):
        text = text.replace("appliances with", "appliances and EV chargers with", 1)
    if any(line.kind == "separate" for line in load.added_loads):
        text += ", and the EV charger at 125% outside the demand factor, as the city requires on this service"
    return text


def capacity_result(load: LoadCalculation, on: str) -> tuple[str, bool]:
    """The service capacity check's result and whether it passes. 220.82 only covers a service of 100 A or more,
    so a smaller service never passes on it."""
    a = load.article
    if not load.method_applies:
        return (f"{load.computed_amps:.1f} A by {a}.82, which applies only to a service of {MIN_SERVICE_AMPS} A or more "
                f"({a}.82(A)): calculate this {load.service_amps} A service by the standard method (Article {a} "
                f"Part III) or {a}.83", False)
    return f"{load.computed_amps:.1f} A computed on {on}", load.computed_amps <= load.service_amps


DEMAND_SOURCES = {
    "utility_12_month": "Utility maximum demand, 12 months",
    "recorded_30_day": "Recorded maximum demand, 30 days (15-minute average)",
}


@dataclass(frozen=True)
class MeasuredDemand:
    """NEC 220.87: the existing load from measured maximum demand, at 125%, plus the new load."""
    peak_kw: float
    source: str
    new_label: str
    new_va: float
    service_amps: int
    volts: int = 240

    @property
    def existing_va(self) -> float:
        return self.peak_kw * 1000 * 1.25

    @property
    def total_va(self) -> float:
        return self.existing_va + self.new_va

    @property
    def amps(self) -> float:
        return self.total_va / self.volts

    @property
    def fits(self) -> bool:
        return self.amps <= self.service_amps
