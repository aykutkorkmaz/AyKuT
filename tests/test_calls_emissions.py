from datetime import datetime, timedelta, timezone

import pytest

from logbook.calls import Point, advance, close_if_stale
from logbook.config import load_aux_boiler_power, load_emission_factors, load_ports
from logbook.emissions import VesselSpecs, compute, main_load
from logbook.phases import ANCHOR, AT_SEA, BERTH, MANOEUVRING, classify

PORT = load_ports()[0]
T0 = datetime(2026, 12, 15, 6, 0, tzinfo=timezone.utc)
BERTH_PT = (38.444, 27.150)
BAY_PT = (38.43, 27.05)


def pt(hours, lat_lon, sog, nav=None):
    return Point(T0 + timedelta(hours=hours), lat_lon[0], lat_lon[1], sog, nav)


def cruise_call_points():
    # seen manoeuvring in the bay at 06:00, at berth hourly 07:00-16:00, leaving at 17:00
    pts = [pt(0, BAY_PT, 8.0), pt(0.5, BAY_PT, 4.0)]
    pts += [pt(h, BERTH_PT, 0.0, 5) for h in range(1, 11)]
    pts += [pt(11, BAY_PT, 10.0)]
    return pts


def test_phases():
    assert classify(*BERTH_PT, 0.0, 5, PORT) == BERTH
    assert classify(*BAY_PT, 0.2, 1, PORT) == ANCHOR
    assert classify(*BAY_PT, 3.0, 0, PORT) == MANOEUVRING
    assert classify(38.49, 26.96, 12.0, 0, PORT) == AT_SEA  # far end of the zone, > 5 nm from berth


def test_one_call_with_berth_times():
    calls = advance(None, cruise_call_points(), PORT, 255805000, timedelta(hours=3))
    assert len(calls) == 1
    c = calls[0]
    assert c.arrival_berth == T0 + timedelta(hours=1)
    assert c.departure_berth == T0 + timedelta(hours=10)
    assert c.status == "open" and c.n_positions == 13


def test_gap_splits_calls_and_stale_call_closes():
    pts = [pt(0, BERTH_PT, 0.0, 5), pt(1, BERTH_PT, 0.0, 5), pt(30, BERTH_PT, 0.0, 5)]
    calls = advance(None, pts, PORT, 1, timedelta(hours=3))
    assert [c.status for c in calls] == ["closed", "open"]
    assert close_if_stale(calls[1], T0 + timedelta(hours=40), timedelta(hours=3))
    assert calls[1].status == "closed"


def test_advance_continues_open_call():
    first = advance(None, cruise_call_points()[:5], PORT, 1, timedelta(hours=3))[0]
    more = advance(first, cruise_call_points()[5:], PORT, 1, timedelta(hours=3))
    assert len(more) == 1 and more[0].n_positions == 13


def test_emissions_berth_dominated_cruise_call():
    specs = VesselSpecs(gross_tonnage=92409, main_engine_kw=58000, design_speed_kn=22, ship_class="cruise")
    res = compute(cruise_call_points(), PORT, specs, load_aux_boiler_power(), load_emission_factors(), year=2026)
    # each interval takes the phase of its first point: 07:00-17:00 berth, 06:00-07:00 manoeuvring
    assert res.hours[BERTH] == pytest.approx(10.0)
    assert res.hours[MANOEUVRING] == pytest.approx(1.0)
    assert res.aux_kwh == pytest.approx(10 * 11480 + 1 * 14900)
    assert res.boiler_kwh == pytest.approx(11 * 500)
    expected_main = (0.5 * main_load(8.0, 22) + 0.5 * main_load(4.0, 22)) * 58000
    assert res.main_kwh == pytest.approx(expected_main)
    co2 = (res.main_kwh * 629.833 + res.aux_kwh * 699.667 + res.boiler_kwh * 958.0) / 1000
    assert res.pollutants_kg["CO2"] == pytest.approx(co2)
    sox = (res.main_kwh * 3.917 + res.aux_kwh * 4.337 + res.boiler_kwh * 5.827) * 0.2 / 1000
    assert res.pollutants_kg["SOX"] == pytest.approx(sox)


def test_unknown_specs_are_flagged_not_guessed():
    res = compute(cruise_call_points(), PORT, VesselSpecs(), load_aux_boiler_power(), load_emission_factors(), 2026)
    assert res.main_kwh is None and res.aux_kwh is None
    assert res.pollutants_kg["CO2"] == 0
    assert any("unknown" in n for n in res.notes)


def test_main_load_cap():
    assert main_load(30, 22) == pytest.approx(min(1.0 * 1.10 * 1.07 * 0.85, 0.98))
    assert main_load(None, 22) == 0.0


def test_ferry_without_gross_tonnage_uses_length_bin():
    specs = VesselSpecs(ship_class="ferry_pax", length_m=38)
    res = compute(cruise_call_points(), PORT, specs, load_aux_boiler_power(), load_emission_factors(), 2026)
    assert res.aux_kwh == pytest.approx(11 * 186)  # Ferry-pax only, < 2,000 gt
    assert res.boiler_kwh == 0
    assert "size bin from length (no gross tonnage)" in res.notes


def test_general_cargo_and_tug_rows():
    table, ef = load_aux_boiler_power(), load_emission_factors()
    cargo = compute(cruise_call_points(), PORT, VesselSpecs(ship_class="general_cargo", length_m=140), table, ef, 2026)
    assert cargo.aux_kwh == pytest.approx(10 * 970 + 1 * 730)  # > 10,000 dwt: berth 970, manoeuvring 730
    tug = compute(cruise_call_points(), PORT, VesselSpecs(ship_class="service_tug"), table, ef, 2026)
    assert tug.aux_kwh == pytest.approx(11 * 50)
