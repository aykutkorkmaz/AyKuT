"""Keep the free database small: store a new position only when it adds information.

A vessel's report is stored when it is the first one, when the vessel moved at least MIN_MOVE_M,
when its speed changed by at least MIN_SOG_CHANGE_KN, when its navigational status changed, or when
MAX_SILENCE has passed since the last stored report (so stationary ships still get a point every
10 minutes, enough for berth and anchor hours).
"""
from __future__ import annotations

from datetime import timedelta

from .ais import Position
from .config import haversine_nm

MIN_MOVE_M = 50.0
MIN_SOG_CHANGE_KN = 1.0
MAX_SILENCE = timedelta(minutes=10)


def worth_storing(new: Position, last: Position | None) -> bool:
    if last is None:
        return True
    if new.ts <= last.ts:
        return False
    if new.ts - last.ts >= MAX_SILENCE:
        return True
    if haversine_nm(new.lat, new.lon, last.lat, last.lon) * 1852 >= MIN_MOVE_M:
        return True
    if (new.sog_kn is not None and last.sog_kn is not None
            and abs(new.sog_kn - last.sog_kn) >= MIN_SOG_CHANGE_KN):
        return True
    return new.nav_status != last.nav_status


def thin(positions: list[Position], last_stored: dict[int, Position]) -> list[Position]:
    """Filter positions against the last stored one per vessel; updates last_stored in place."""
    keep = []
    for pos in sorted(positions, key=lambda p: p.ts):
        if worth_storing(pos, last_stored.get(pos.mmsi)):
            keep.append(pos)
            last_stored[pos.mmsi] = pos
    return keep
