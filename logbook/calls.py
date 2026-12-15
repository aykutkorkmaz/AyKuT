"""Turn AIS points inside a port zone into port calls (arrival, berth time, departure)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .config import Port
from .phases import BERTH, classify


@dataclass
class Point:
    ts: datetime
    lat: float
    lon: float
    sog_kn: float | None
    nav_status: int | None


@dataclass
class Call:
    port_id: str
    mmsi: int
    first_seen: datetime
    last_seen: datetime
    arrival_berth: datetime | None = None
    departure_berth: datetime | None = None
    status: str = "open"
    n_positions: int = 0
    call_id: int | None = None
    points: list[Point] = field(default_factory=list, repr=False)


def advance(call: Call | None, points: list[Point], port: Port, mmsi: int, close_gap: timedelta) -> list[Call]:
    """Extend an open call with new points, closing it and opening a new one after a long gap.

    Returns every call touched, in time order; all but the last are closed.
    """
    out: list[Call] = []
    for p in sorted(points, key=lambda x: x.ts):
        if call is not None and p.ts <= call.last_seen and call.n_positions:
            continue  # already processed
        if call is None or p.ts - call.last_seen > close_gap:
            if call is not None:
                call.status = "closed"
                out.append(call)
            call = Call(port_id=port.port_id, mmsi=mmsi, first_seen=p.ts, last_seen=p.ts)
        call.last_seen = p.ts
        call.n_positions += 1
        call.points.append(p)
        if classify(p.lat, p.lon, p.sog_kn, p.nav_status, port) == BERTH:
            call.arrival_berth = call.arrival_berth or p.ts
            call.departure_berth = p.ts
    if call is not None:
        out.append(call)
    return out


def close_if_stale(call: Call, now: datetime, close_gap: timedelta) -> bool:
    if call.status == "open" and now - call.last_seen > close_gap:
        call.status = "closed"
        return True
    return False
