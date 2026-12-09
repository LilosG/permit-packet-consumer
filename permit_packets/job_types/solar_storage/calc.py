"""Residential Solar PV & Battery Storage (ESS) engineering checks (NEC Articles 690, 705, 706)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from permit_packets.core.editions import load_article, nec_year
from permit_packets.core.checks import Check
from permit_packets.core.circuits import CONTINUOUS_FACTOR
from permit_packets.core.editions import section
from permit_packets.core.conductors import (
    BUS_BACKFEED_FACTOR, FEEDER_VOLTS, MAX_FEEDER_VOLTAGE_DROP_PERCENT,
    Branch, branch_conduit, size_branch, solar_fits, wire_label,
)
from permit_packets.core.heat import exposure_flags
from permit_packets.core.job_inputs import display_number
from permit_packets.core.load_calculation import HomeLoads, LoadCalculation, calculate_load, capacity_result
from permit_packets.core.panel_data import gec_check, interrupting_rating_check, panel_flags
from permit_packets.core.panel_schedule import ExistingCircuit, MISSING_FLAG, panel_schedule_check
from permit_packets.core.property_plan import PropertyPlan
from permit_packets.core.raceways import above_ground
from permit_packets.jurisdictions import ORO_VALLEY, Jurisdiction

Coupling = Literal["dc_coupled", "ac_coupled", "solar_only"]
Interconnection = Literal["load_side_120", "supply_side_tap", "main_breaker_derate"]
SystemLocation = Literal["exterior_wall", "garage"]
Wiring = Literal["EMT", "PVC", "RMC"]

COUPLING_LABELS = {
    "dc_coupled": "DC-coupled hybrid solar + battery",
    "ac_coupled": "AC-coupled solar PV + battery ESS",
    "solar_only": "grid-tied solar PV system",
}
INTERCONNECTION_LABELS = {
    "load_side_120": "Load-side backfeed (NEC 705.12(B) 120% rule)",
    "supply_side_tap": "Supply-side service tap (NEC 705.11)",
    "main_breaker_derate": "Main breaker derate + 120% busbar rule",
}
LOCATION_LABELS = {"exterior_wall": "exterior wall", "garage": "attached garage"}
DEGREE = "\N{DEGREE SIGN}"
BURIAL_COVER_IN = 18


@dataclass(frozen=True)
class SolarStorageJob:
    customer: str
    address: str
    contractor: str
    license_number: str
    home: HomeLoads
    service_amps: int
    bus_amps: int
    open_breaker_spaces: int
    coupling: Coupling
    pv_kw_dc: float
    pv_breaker_amps: int
    battery_kwh: float = 0.0
    battery_breaker_amps: int = 0
    interconnection: Interconnection = "load_side_120"
    derated_main_amps: int | None = None
    system_model: str = ""
    location: SystemLocation = "exterior_wall"
    wiring: Wiring = "EMT"
    run_ft: int = 30
    trench_ft: int = 0
    rapid_shutdown: bool = True
    ess_disconnect: bool = True
    terminals_75c: bool = True
    inverter_output_amps: float | None = None  # all inverters' maximum continuous AC output, from the data sheets
    jurisdiction: Jurisdiction = ORO_VALLEY
    plan: PropertyPlan | None = None
    existing_circuits: tuple[ExistingCircuit, ...] = ()
    available_fault_current_a: int | None = None
    equipment_aic_ka: int = 10
    panel_location: str = ""
    panel_bus_amps: int | None = None
    panel_main: str | None = None
    gec_size: str = ""
    data_sheet_attached: bool = False

    @property
    def sun_exposed(self) -> bool:
        return self.location == "exterior_wall" or self.trench_ft > 0

    @property
    def design_ambient_f(self) -> int | None:
        return self.jurisdiction.design_ambient_f if self.sun_exposed else None

    @property
    def effective_main_amps(self) -> int:
        return self.derated_main_amps if (self.interconnection == "main_breaker_derate" and self.derated_main_amps) else self.service_amps

    @property
    def total_backfeed_amps(self) -> int:
        return self.pv_breaker_amps + (self.battery_breaker_amps if self.coupling == "ac_coupled" else 0)

    @property
    def source_amps(self) -> float:
        """What the busbar rule counts for the power sources: 125% of the inverters' output current, or, without
        it, the backfeed breakers, which are never smaller than that (705.12(B))."""
        if self.inverter_output_amps:
            return self.inverter_output_amps * CONTINUOUS_FACTOR
        return self.total_backfeed_amps

    @property
    def spaces_needed(self) -> int:
        if self.interconnection == "supply_side_tap":
            return 0
        return 4 if self.coupling == "ac_coupled" else 2


@dataclass(frozen=True)
class OutputCircuit:
    """One inverter output circuit to the main panel, on its own backfed breaker."""
    label: str
    breaker: int
    branch: Branch
    conduit_size: str
    raceway_text: str


@dataclass(frozen=True)
class SolarStoragePacket:
    job: SolarStorageJob
    load: LoadCalculation
    breaker: int  # all backfed breakers together, as the busbar rule counts them
    branch: Branch  # the PV (or hybrid) inverter circuit
    conduit_size: str
    checks: list[Check]
    flags: list[str] = field(default_factory=list)
    raceway_text: str = ""
    circuits: tuple[OutputCircuit, ...] = ()  # every output circuit: the PV inverter, then an AC-coupled battery

    @property
    def ready(self) -> bool:
        return all(check.passed or check.neutral for check in self.checks)


def build_solar_storage_packet(job: SolarStorageJob) -> SolarStoragePacket:
    notes: list[str] = []
    drawn = above_ground(job.jurisdiction, job.wiring, "solar/ESS output circuit")
    if drawn.note:
        notes.append(drawn.note)
    breaker = job.total_backfeed_amps

    def output_circuit(label: str, circuit_breaker: int) -> OutputCircuit:
        # Each output circuit is sized for its own backfed breaker; voltage drop at 80% of it, the inverter output
        # the breaker is sized at 125% of (690.9(B)).
        circuit = size_branch(
            breaker=circuit_breaker, load_amps=circuit_breaker * 0.8, run_ft=job.run_ft,
            terminals_75c=job.terminals_75c, ambient_f=job.design_ambient_f,
        )
        if job.trench_ft > 0 and job.wiring != "PVC":
            conduit = branch_conduit(circuit, 3, "PVC")
            above = branch_conduit(circuit, 3, drawn.kind)
            text = f"{conduit} PVC underground, {above} {drawn.kind} above ground"
        else:
            conduit = branch_conduit(circuit, 3, drawn.kind)
            text = f"{conduit} {drawn.kind}"
        return OutputCircuit(label, circuit_breaker, circuit, conduit, text)

    first_label = "Hybrid inverter output" if job.coupling == "dc_coupled" else "PV inverter output"
    circuits = [output_circuit(first_label, job.pv_breaker_amps)]
    if job.coupling == "ac_coupled":
        circuits.append(output_circuit("Battery inverter output", job.battery_breaker_amps))
    branch, conduit, raceway_text = circuits[0].branch, circuits[0].conduit_size, circuits[0].raceway_text

    load = calculate_load(job.home, service_amps=job.effective_main_amps, volts=FEEDER_VOLTS,
                          edition=nec_year(job.jurisdiction))
    max_bus_total = int(job.bus_amps * BUS_BACKFEED_FACTOR)
    source = job.source_amps
    source_text = (f"{display_number(source)} A ({display_number(job.inverter_output_amps)} A inverter output x 125%)"
                   if job.inverter_output_amps else f"{breaker} A backfeed breaker(s)")
    busbar_rule = section(job.jurisdiction, "busbar_120")
    if job.interconnection == "supply_side_tap":
        bus_ok = True
        bus_result = f"Supply-side tap ahead of {job.effective_main_amps} A main (NEC 705.11)"
    else:
        bus_ok = solar_fits(job.bus_amps, job.effective_main_amps, source)
        bus_result = (f"{job.effective_main_amps} A main + {source_text} = "
                      f"{display_number(job.effective_main_amps + source)} A vs {max_bus_total} A max "
                      f"(120% of {job.bus_amps} A bus)")

    spaces_ok = job.open_breaker_spaces >= job.spaces_needed
    checks: list[Check] = [
        Check(f"Busbar 120% rule (NEC {busbar_rule})", bus_result, bus_ok),
        Check(f"Service load capacity (NEC {load.article}.82)", *capacity_result(load, f"the {job.effective_main_amps} A main breaker")),
        Check("Panel spaces", f"{job.open_breaker_spaces} open, {job.spaces_needed} needed", spaces_ok),
        Check("Rapid shutdown (NEC 690.12)", "Initiation & array boundary rapid shutdown included" if job.rapid_shutdown else "Rapid shutdown required for rooftop PV (NEC 690.12)", job.rapid_shutdown),
    ]
    if job.battery_kwh > 0:
        checks.append(Check("ESS disconnect (NEC 706.15)", f"{display_number(job.battery_kwh)} kWh UL 9540 ESS with lockable disconnect" if job.ess_disconnect else "Lockable ESS disconnect required (NEC 706.15)", job.ess_disconnect))
    if job.inverter_output_amps and breaker < job.inverter_output_amps * CONTINUOUS_FACTOR:
        checks.append(Check(
            "Backfeed breaker rating (690.9(B))",
            f"{breaker} A of backfed breakers is below 125% of the {display_number(job.inverter_output_amps)} A inverter "
            f"output ({display_number(job.inverter_output_amps * CONTINUOUS_FACTOR)} A)", False))
    column = 75 if job.terminals_75c else 60
    for circuit in circuits:
        named = f"{circuit.label}: " if len(circuits) > 1 else ""
        wires = circuit.branch
        checks += [
            Check("Conductors", f"{named}3 {wire_label(wires.wire.size)} Cu + {wire_label(wires.egc)} EGC, "
                  f"{wires.wire.ampacity(job.terminals_75c)} A at {column}{DEGREE}C on a {circuit.breaker} A breaker", True),
            Check("Voltage drop", f"{named}{wires.vd_volts:.1f} V, {wires.vd_percent:.1f}% over {job.run_ft} ft",
                  wires.vd_percent <= MAX_FEEDER_VOLTAGE_DROP_PERCENT),
            Check("Conduit fill", f"{named}4 wires in {circuit.raceway_text}, 40% fill", True),
        ]
    checks += [
        interrupting_rating_check(job),
        panel_schedule_check(job),
    ]
    gec = gec_check(job, service_amps=job.effective_main_amps)
    if gec:
        checks.append(gec)

    flags = [f"Install solar backfeed breaker(s) at the opposite end of the busbar from the main breaker (NEC {busbar_rule})."]
    if not job.inverter_output_amps:
        flags.append("Enter the inverters' maximum continuous output current from the data sheets: the busbar check "
                     "then counts 125% of it, as 705.12(B) does, and the point-of-interconnection label shows it (690.54).")
    flags += notes
    flags.append("Install permanent NEC 690.56(C) rapid-shutdown and NEC 705.10 / 706.21 directory placards at the service.")
    if job.battery_kwh > 0 and job.location == "garage":
        flags.append("Confirm IRC R328 / NFPA 855 battery spacing (3 ft separation) and heat detector / bollard protection in garage.")
    if job.trench_ft:
        flags.append(f"Call 811 before trenching. Confirm {BURIAL_COVER_IN} in of cover for PVC (300.5).")
    flags += exposure_flags(job)
    if not job.existing_circuits:
        flags.append(MISSING_FLAG)
    flags += panel_flags(job, service_amps=job.effective_main_amps)
    if job.plan is None:
        flags.append("This site plan is a schematic. Replace it with the property's plan before submitting.")
    checklist = job.jurisdiction.checklist_for("solar_storage")
    flags += [note.text for note in checklist.notes if note.when in ({"always"} | ({"trench"} if job.trench_ft else set()))]
    flags.append(checklist.code_note)

    return SolarStoragePacket(
        job=job, load=load, breaker=breaker, branch=branch, conduit_size=conduit,
        checks=checks, flags=flags, raceway_text=raceway_text, circuits=tuple(circuits),
    )
