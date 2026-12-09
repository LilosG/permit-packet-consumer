"""Hand-calculated checks of the numbers the packets print, against the NEC tables and rules they cite."""
from dataclasses import replace

import pytest

from permit_packets.core.editions import nec_year, section
from permit_packets.core.heat import AMPACITY_90C, correction_factor, heat_calc
from permit_packets.core.load_calculation import HomeLoads, LoadLine, calculate_load, capacity_result
from permit_packets.jurisdictions import jurisdiction_by_key
from permit_packets.job_types.generator.calc import GeneratorJob, build_generator_packet
from permit_packets.job_types.solar_storage.calc import SolarStorageJob, build_solar_storage_packet

# NEC Table 310.16, 90 C column, aluminum: #8 45, #6 55, #4 75.
def test_aluminum_90c_ampacities_match_table_310_16():
    assert AMPACITY_90C["aluminum"]["8"] == 45
    assert AMPACITY_90C["aluminum"]["6"] == 55
    assert AMPACITY_90C["aluminum"]["4"] == 75


def test_aluminum_6_outdoors_uses_55_a():
    # 104 F is 40 C: factor 0.91. 55 A x 0.91 = 50.05 A, limited to the 50 A 75 C column.
    calc = heat_calc("6", "aluminum", 104, cap_a=50, carries_a=50)
    assert calc.base_90c == 55 and calc.factor == 0.91
    assert calc.corrected_a == pytest.approx(50.05) and calc.usable_a == 50 and calc.passed


@pytest.mark.parametrize("ambient_f, factor", [
    (50, 1.15), (59, 1.12), (68, 1.08), (77, 1.04), (86, 1.00), (87, 0.96), (104, 0.91), (105, 0.87), (122, 0.82),
])
def test_correction_factor_rows_of_table_310_15_b_1(ambient_f, factor):
    # Table 310.15(B)(1)(1), 90 C column, by the Fahrenheit ranges it prints (50 F is 10 C, 59 F 15 C, 68 F 20 C).
    assert correction_factor(ambient_f) == factor


def _general(**kw):
    # 2,000 sq ft x 3 = 6,000; two small-appliance circuits 3,000; laundry 1,500: 10,500 VA.
    return HomeLoads(square_feet=2000, **kw)


def test_resistance_heat_with_fewer_than_four_controls_counts_65_percent():
    load = calculate_load(_general(heating_va=10000, heating_type="resistance_1_3", cooling_va=5000), service_amps=200)
    # 10,000 + 500 x 40% = 10,200; heating 10,000 x 65% = 6,500 beats 5,000 cooling; 16,700 / 240 = 69.58 A.
    assert load.demand_va == 10200 and load.hvac_label == "Heating" and load.hvac_va == 6500
    assert load.total_va == 16700 and load.computed_amps == pytest.approx(69.583, abs=0.001)


def test_resistance_heat_with_four_or_more_controls_counts_40_percent():
    load = calculate_load(_general(heating_va=20000, heating_type="resistance_4_plus", cooling_va=5000), service_amps=200)
    assert load.hvac_va == 8000  # 20,000 x 40%


def test_heat_pump_backup_heat_counts_65_percent_added_to_the_compressor():
    load = calculate_load(_general(heating_va=6000, supplemental_va=10000, cooling_va=6000), service_amps=200)
    assert load.hvac_va == 12500  # 6,000 + 10,000 x 65%
    locked = calculate_load(_general(heating_va=6000, supplemental_va=10000, heat_lockout=True, cooling_va=6000),
                            service_amps=200)
    assert locked.hvac_va == 6500  # the larger of 6,000 and 6,500


def test_heat_counted_at_100_percent_by_default():
    load = calculate_load(_general(heating_va=10000, cooling_va=5000), service_amps=200)
    assert load.hvac_va == 10000 and load.hvac_basis == "100% of nameplate"


def test_220_82_does_not_verify_a_service_under_100_a():
    load = calculate_load(HomeLoads(square_feet=600), service_amps=60)
    result, passed = capacity_result(load, "the 60 A service")
    assert not passed and "220.82(A)" in result
    ok = calculate_load(HomeLoads(square_feet=600), service_amps=100)
    assert capacity_result(ok, "the 100 A service")[1]


def _generator(kw, **extra):
    return GeneratorJob(customer="T", address="1 Main St", contractor="C", license_number="1",
                        home=_general(range_va=12000, dryer_va=5000, water_heater_va=4500, cooling_va=7200),
                        service_amps=200, open_breaker_spaces=4, transfer_type="automatic_transfer_switch",
                        generator_kw=kw, inlet_amps=200, **extra)


def test_whole_home_200_a_transfer_feeder_is_sized_past_1_copper():
    packet = build_generator_packet(_generator(30))
    # 200 A at 75 C: 3/0 Cu (200 A); EGC #6 Cu (250.122, 200 A).
    assert packet.branch.wire.size == "3/0" and packet.branch.egc == "6"
    assert any("3/0 Cu" in c.result for c in packet.checks if c.name == "Conductors")


def test_automatic_transfer_is_checked_against_the_generator_not_the_ats_rating():
    # 10,500 + 21,500 = 32,000 VA general: 10,000 + 22,000 x 40% = 18,800; + 7,200 AC = 26,000 VA = 108.3 A.
    small = build_generator_packet(_generator(20))  # 20,000 / 240 = 83.3 A
    check = next(c for c in small.checks if c.name.startswith("Generator capacity"))
    assert not check.passed and "108.3 A" in check.result and "83.3 A" in check.result
    big = build_generator_packet(_generator(30))  # 125 A
    assert next(c for c in big.checks if c.name.startswith("Generator capacity")).passed


def _solar(**extra):
    base = dict(customer="T", address="1 Main St", contractor="C", license_number="1", home=_general(),
                service_amps=200, bus_amps=225, open_breaker_spaces=6, coupling="ac_coupled", pv_kw_dc=8,
                pv_breaker_amps=40, battery_kwh=13.5, battery_breaker_amps=30)
    return SolarStorageJob(**{**base, **extra})


def test_ac_coupled_system_sizes_each_output_circuit_on_its_own_breaker():
    packet = build_solar_storage_packet(_solar())
    pv, battery = packet.circuits
    # 40 A breaker: #10 Cu is limited to 30 A (240.4(D)), so #8 (50 A at 75 C), #10 EGC (250.122).
    assert (pv.breaker, pv.branch.wire.size, pv.branch.egc) == (40, "8", "10")
    # 30 A breaker: #10 Cu (35 A at 75 C, 30 A max), #10 EGC.
    assert (battery.breaker, battery.branch.wire.size, battery.branch.egc) == (30, "10", "10")
    # 120% rule with the breakers: 200 + 70 = 270 A vs 225 x 120% = 270 A.
    assert packet.breaker == 70
    assert next(c for c in packet.checks if c.name.startswith("Busbar")).passed


def test_busbar_rule_counts_125_percent_of_inverter_output_when_given():
    packet = build_solar_storage_packet(_solar(bus_amps=200, inverter_output_amps=32))
    busbar = next(c for c in packet.checks if c.name.startswith("Busbar"))
    # 200 + 32 x 125% = 240 A vs 200 x 120% = 240 A: passes, where the 70 A of breakers would not.
    assert busbar.passed and "40 A (32 A inverter output x 125%)" in busbar.result
    assert not next(c for c in build_solar_storage_packet(_solar(bus_amps=200)).checks
                    if c.name.startswith("Busbar")).passed


def test_backfeed_breakers_below_125_percent_of_inverter_output_fail():
    packet = build_solar_storage_packet(_solar(coupling="solar_only", battery_kwh=0, battery_breaker_amps=0,
                                               pv_breaker_amps=30, inverter_output_amps=32))
    check = next(c for c in packet.checks if c.name.startswith("Backfeed breaker rating"))
    assert not check.passed  # 30 A < 32 x 125% = 40 A


@pytest.mark.parametrize("edition, busbar, standby", [
    ("2020 NEC", "705.12(B)(3)(2)", "702.4(B)(2)"),
    ("2023 NEC", "705.12(B)(2)", "702.4(A)(2)"),
    ("2025 CEC (2023 NEC)", "705.12(B)(2)", "702.4(A)(2)"),
    ("2026 NEC", "705.12(B)", "702.4"),
    ("", "705.12(B)", "702.4"),
])
def test_sections_are_cited_in_the_city_edition_numbering(edition, busbar, standby):
    city = replace(jurisdiction_by_key("oro-valley-az"), nec_edition=edition)
    assert section(city, "busbar_120") == busbar and section(city, "standby_automatic") == standby
    assert nec_year(city) == (int(edition[:4]) if edition and "CEC" not in edition else 2023 if edition else None)


def test_2026_nec_optional_method_uses_2_va_and_the_first_8_kva():
    # 120.82(B): 2,000 sq ft x 2 VA = 4,000 + 3,000 + 1,500 = 8,500; 8,000 + 500 x 40% = 8,200 VA.
    load = calculate_load(HomeLoads(square_feet=2000), service_amps=200, edition=2026)
    assert load.subtotal_va == 8500 and load.demand_va == 8200
    assert load.first_tier_va == 8000 and load.article == "120"
    # The 2023 NEC on the same home: 6,000 + 4,500 = 10,500; 10,000 + 500 x 40% = 10,200 VA.
    assert calculate_load(HomeLoads(square_feet=2000), service_amps=200, edition=2023).demand_va == 10200


def test_a_2026_city_packet_cites_article_120():
    from permit_packets.job_types.ev_charger.calc import EvJob, build_ev_packet
    austin = jurisdiction_by_key("austin-tx")
    assert nec_year(austin) == 2026
    packet = build_ev_packet(EvJob(customer="T", address="1 Main St", contractor="C", license_number="1",
                                   home=HomeLoads(square_feet=2000), service_amps=200, open_breaker_spaces=4,
                                   charger_amps=48, location="attached_garage", run_ft=30, trench_ft=0,
                                   jurisdiction=austin))
    assert packet.load.article == "120" and packet.load.demand_va == 8200
    # EV at 100% of nameplate, outside the demand factor (120.82(D)): 48 A x 240 V = 11,520 VA.
    assert packet.load.total_va == 8200 + 11520


# ---- New loads counted where NEC 220.82 puts them ----


BASE = HomeLoads(square_feet=2000, range_va=12000, dryer_va=5000, water_heater_va=4500, cooling_va=5000)
# 6,000 + 3,000 + 1,500 + 12,000 + 5,000 + 4,500 = 32,000 VA of general loads before anything new.


def test_new_appliance_and_2023_ev_charger_join_the_general_loads():
    load = calculate_load(BASE, service_amps=200, edition=2023, added_loads=[
        LoadLine("EV charger", "Nameplate", 11520, "ev_charger"), LoadLine("Hot tub", "Nameplate", 7500)])
    assert load.subtotal_va == 32000 + 11520 + 7500
    assert load.demand_va == 10000 + (51020 - 10000) * 0.4
    assert load.hvac_va == 5000 and load.added_loads == []
    assert load.total_va == load.demand_va + 5000


def test_2026_ev_charger_is_added_at_100_percent_outside_the_general_loads():
    load = calculate_load(BASE, service_amps=200, edition=2026,
                          added_loads=[LoadLine("EV charger", "Nameplate", 11520, "ev_charger")])
    general = 2000 * 2 + 3000 + 1500 + 12000 + 5000 + 4500  # 120.82(B): 2 VA per sq ft
    assert load.subtotal_va == general
    assert load.total_va == 8000 + (general - 8000) * 0.4 + 5000 + 11520


def test_new_air_conditioning_adds_to_cooling_only():
    load = calculate_load(BASE, service_amps=200, added_loads=[LoadLine("AC", "Nameplate", 3000, "cooling")])
    assert load.subtotal_va == 32000 and load.hvac_va == 8000 and load.hvac_label == "Air conditioning"


def test_new_heat_pump_counts_on_both_sides_of_the_larger_of_rule():
    heated = HomeLoads(square_feet=2000, heating_va=10000, cooling_va=5000)
    load = calculate_load(heated, service_amps=200, added_loads=[LoadLine("Heat pump", "Nameplate", 3600, "heat_pump")])
    assert load.hvac_label == "Heating" and load.hvac_va == 13600  # 10,000 + 3,600 beats 5,000 + 3,600
    assert load.subtotal_va == 6000 + 3000 + 1500


def test_san_jose_counts_the_charger_at_125_percent_on_a_service_of_125_amps_or_less():
    from permit_packets.job_types.ev_charger.calc import EvJob, build_ev_packet
    sj = jurisdiction_by_key("san-jose-ca")
    job = dict(customer="T", address="1 Main St", contractor="C", license_number="1", home=BASE,
               open_breaker_spaces=4, charger_amps=32, location="attached_garage", run_ft=30, trench_ft=0,
               jurisdiction=sj)
    small = build_ev_packet(EvJob(service_amps=125, **job)).load
    assert small.added_loads[0].va == 32 * 240 * 1.25 and small.subtotal_va == 32000
    large = build_ev_packet(EvJob(service_amps=200, **job)).load
    assert large.added_loads == [] and large.subtotal_va == 32000 + 32 * 240
