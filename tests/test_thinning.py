from datetime import datetime, timedelta, timezone

from logbook.ais import Position
from logbook.thinning import thin

T0 = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)


def p(minutes, lat=38.444, lon=27.15, sog=0.0, nav=5, mmsi=1):
    return Position(mmsi, T0 + timedelta(minutes=minutes), lat, lon, sog, None, nav)


def test_moored_ship_kept_every_10_minutes():
    kept = thin([p(m) for m in range(0, 31)], {})
    assert [k.ts.minute for k in kept] == [0, 10, 20, 30]


def test_moving_ship_kept_each_minute():
    pts = [p(m, lat=38.40 + m * 0.002, sog=10, nav=0) for m in range(5)]  # ~220 m per minute
    assert len(thin(pts, {})) == 5


def test_speed_or_status_change_kept_and_duplicates_dropped():
    last = {}
    assert len(thin([p(0), p(0)], last)) == 1  # same report twice
    assert len(thin([p(1, sog=2.0, nav=0)], last)) == 1  # starts moving
    assert len(thin([p(2, sog=2.2, nav=0)], last)) == 0  # small change, not moved 50 m
