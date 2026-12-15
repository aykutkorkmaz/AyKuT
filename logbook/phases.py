"""Operating phase of a ship at one AIS point inside a port zone.

Adapted from the speed bands of the ICCT 2017 / IMO 2020 bottom-up method:
  < 1 kn   -> berth (inside the berth area) or anchor (elsewhere)
  1-5 kn   -> manoeuvring
  > 5 kn   -> manoeuvring within 5 nm of the berth area, otherwise at_sea
AIS navigational status 1 (at anchor) or 5 (moored) refines the < 1 kn case.
"""
from __future__ import annotations

from .config import Port

BERTH, ANCHOR, MANOEUVRING, AT_SEA = "berth", "anchor", "manoeuvring", "at_sea"
PHASES = (AT_SEA, MANOEUVRING, ANCHOR, BERTH)


def classify(lat: float, lon: float, sog_kn: float | None, nav_status: int | None, port: Port) -> str:
    sog = sog_kn if sog_kn is not None else (0.0 if nav_status in (1, 5) else None)
    if sog is None:
        return BERTH if port.berth.contains(lat, lon) else MANOEUVRING
    if sog < 1:
        if nav_status == 1:
            return ANCHOR
        if nav_status == 5 or port.berth.contains(lat, lon):
            return BERTH
        return ANCHOR
    if sog <= 5:
        return MANOEUVRING
    return MANOEUVRING if port.distance_to_berth_nm(lat, lon) <= 5 else AT_SEA
