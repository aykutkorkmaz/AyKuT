"""Energy and emissions of one port call, bottom-up from AIS points.

Method (see README): ICCT 2017 / Fourth IMO GHG Study 2020 style.
- Each interval between two consecutive AIS points takes the phase and speed of its first point.
- Main engine load = (speed / design speed)^3 x weather 1.10 x fouling 1.07 x draft 0.85, capped at 0.98;
  main engine off at berth and at anchor.
- Auxiliary engine and boiler power from a table by ship class, gross tonnage and phase.
- Emission factors in g/kWh per engine; SOx and PM scaled for 0.5% sulphur fuel from 2020.
Only observed time is counted: the part of the approach before the first AIS point is not.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta

from .calls import Point
from .config import Port, PowerRow
from .phases import ANCHOR, BERTH, PHASES, classify

METHOD_VERSION = "icct2017-imo2020-v0.1"
WEATHER, FOULING, DRAFT, MAX_LOAD = 1.10, 1.07, 0.85, 0.98


@dataclass
class VesselSpecs:
    gross_tonnage: float | None = None
    main_engine_kw: float | None = None
    design_speed_kn: float | None = None
    ship_class: str | None = None
    length_m: float | None = None


@dataclass
class CallEmissions:
    hours: dict = field(default_factory=lambda: {p: 0.0 for p in PHASES})
    main_kwh: float | None = 0.0
    aux_kwh: float | None = 0.0
    boiler_kwh: float | None = 0.0
    pollutants_kg: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)


def size_for(table: list[PowerRow], specs: "VesselSpecs") -> tuple[float | None, str | None]:
    """Size used to pick the power bin, and a note when it is a stand-in.

    Gross tonnage is used when known. Without it, ferries and general cargo ships are binned by length
    (an assumption, noted on the call); cruise ships need their real gross tonnage."""
    units = {r.size_unit for r in table if r.ship_class == specs.ship_class}
    if not units:
        return None, None
    unit = units.pop()
    if unit == "none":
        return 0.0, None
    if unit == "gt" and specs.gross_tonnage is not None:
        return specs.gross_tonnage, None
    length = specs.length_m
    if specs.ship_class in ("ferry_pax", "ferry_ropax") and length:
        return (1000.0 if length < 70 else 5000.0), "size bin from length (no gross tonnage)"
    if specs.ship_class == "general_cargo" and length:
        dwt = 2000.0 if length < 100 else 7500.0 if length < 130 else 15000.0
        return dwt, "deadweight bin from length"
    return None, None


def lookup_power(table: list[PowerRow], ship_class: str | None, size: float | None, engine: str) -> dict | None:
    if not ship_class or size is None:
        return None
    for row in table:
        if row.ship_class == ship_class and row.engine == engine and row.size_min <= size < row.size_max:
            return row.kw
    return None


def main_load(sog_kn: float | None, design_speed_kn: float) -> float:
    if not sog_kn or sog_kn <= 0:
        return 0.0
    speed_factor = min((sog_kn / design_speed_kn) ** 3, 1.0)
    return min(speed_factor * WEATHER * FOULING * DRAFT, MAX_LOAD)


def compute(points: list[Point], port: Port, specs: VesselSpecs, power_table: list[PowerRow],
            factors: dict, year: int, max_interval: timedelta = timedelta(hours=3)) -> CallEmissions:
    res = CallEmissions()
    pts = sorted(points, key=lambda p: p.ts)
    size, size_note = size_for(power_table, specs)
    if size_note:
        res.notes.append(size_note)
    aux = lookup_power(power_table, specs.ship_class, size, "aux")
    boiler = lookup_power(power_table, specs.ship_class, size, "boiler")
    has_main = bool(specs.main_engine_kw and specs.design_speed_kn)
    if aux is None:
        res.aux_kwh = res.boiler_kwh = None
        res.notes.append("aux/boiler not estimated: ship class or size unknown")
    if not has_main:
        res.main_kwh = None
        res.notes.append("main engine not estimated: installed power or design speed unknown")

    for a, b in zip(pts, pts[1:]):
        dt = b.ts - a.ts
        if dt > max_interval:
            res.notes.append(f"gap of {dt} not counted")
            continue
        h = dt.total_seconds() / 3600
        phase = classify(a.lat, a.lon, a.sog_kn, a.nav_status, port)
        res.hours[phase] += h
        if has_main and phase not in (BERTH, ANCHOR):
            res.main_kwh += main_load(a.sog_kn, specs.design_speed_kn) * specs.main_engine_kw * h
        if aux is not None:
            res.aux_kwh += aux[phase] * h
            res.boiler_kwh += (boiler or {}).get(phase, 0.0) * h

    for pollutant, ef in factors.items():
        scale = ef["post2020_scale"] if year >= 2020 else 1.0
        grams = 0.0
        for engine, kwh in (("main", res.main_kwh), ("aux", res.aux_kwh), ("boiler", res.boiler_kwh)):
            if kwh:
                grams += kwh * ef[engine] * scale
        res.pollutants_kg[pollutant] = grams / 1000
    return res
