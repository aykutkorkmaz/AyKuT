"""Sample the AIS stream (aisstream-compatible /v0 WebSocket, e.g. Open Waters) for a few minutes.

The free feeds are snapshots of terrestrial AIS, so each hourly run listens long enough to catch
moored ships too: class A transponders report about every 3 minutes when moored, so listen 4+ minutes.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable

from .config import Port

log = logging.getLogger(__name__)

MESSAGE_TYPES = ["PositionReport", "StandardClassBPositionReport", "ShipStaticData"]


@dataclass
class Position:
    mmsi: int
    ts: datetime
    lat: float
    lon: float
    sog_kn: float | None
    cog_deg: float | None
    nav_status: int | None
    ship_name: str | None = None


@dataclass
class Static:
    mmsi: int
    imo: int | None
    name: str | None
    call_sign: str | None
    ais_ship_type: int | None
    length_m: float | None
    beam_m: float | None
    max_draught_m: float | None


_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})(\.\d+)?")


def parse_time(value: str | None) -> datetime:
    """Parse aisstream's 'time_utc' ('2026-12-15 10:01:02.123456789 +0000 UTC') or ISO strings."""
    if value:
        m = _TS_RE.match(value.strip())
        if m:
            frac = (m.group(3) or ".0")[:7]
            return datetime.fromisoformat(f"{m.group(1)}T{m.group(2)}{frac}").replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc)


def _clean(text) -> str | None:
    if text is None:
        return None
    text = str(text).replace("@", " ").strip()
    return text or None


def _num(value, invalid=None):
    if value is None:
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if invalid is not None and v >= invalid:
        return None
    return v


def parse_message(raw: dict) -> Position | Static | None:
    """Turn one aisstream-format envelope into a Position or Static record."""
    mtype = raw.get("MessageType")
    meta = raw.get("MetaData") or raw.get("Metadata") or {}
    body = (raw.get("Message") or {}).get(mtype) or {}
    mmsi = meta.get("MMSI") or body.get("UserID")
    if not mmsi:
        return None
    mmsi = int(mmsi)
    if mtype in ("PositionReport", "StandardClassBPositionReport"):
        lat = body.get("Latitude", meta.get("latitude"))
        lon = body.get("Longitude", meta.get("longitude"))
        if lat is None or lon is None or abs(lat) > 90 or abs(lon) > 180:
            return None
        return Position(
            mmsi=mmsi, ts=parse_time(meta.get("time_utc")), lat=float(lat), lon=float(lon),
            sog_kn=_num(body.get("Sog"), invalid=102.3), cog_deg=_num(body.get("Cog"), invalid=360),
            nav_status=body.get("NavigationalStatus"), ship_name=_clean(meta.get("ShipName")),
        )
    if mtype == "ShipStaticData":
        dim = body.get("Dimension") or {}
        a, b, c, d = (dim.get(k) or 0 for k in ("A", "B", "C", "D"))
        imo = body.get("ImoNumber") or None
        return Static(
            mmsi=mmsi, imo=int(imo) if imo else None, name=_clean(body.get("Name") or meta.get("ShipName")),
            call_sign=_clean(body.get("CallSign")), ais_ship_type=body.get("Type"),
            length_m=float(a + b) if (a + b) else None, beam_m=float(c + d) if (c + d) else None,
            max_draught_m=_num(body.get("MaximumStaticDraught")) or None,
        )
    return None


def subscription(api_key: str | None, ports: Iterable[Port]) -> dict:
    boxes = [[[p.zone.min_lat, p.zone.min_lon], [p.zone.max_lat, p.zone.max_lon]] for p in ports]
    msg = {"BoundingBoxes": boxes, "FilterMessageTypes": MESSAGE_TYPES}
    if api_key:
        msg["APIKey"] = api_key
    return msg


async def _listen(url: str, sub: dict, seconds: int) -> list[dict]:
    import websockets  # imported here so tests of the parser need no network library

    out: list[dict] = []
    deadline = time.monotonic() + seconds
    async with websockets.connect(url, open_timeout=30, max_size=2**22) as ws:
        await ws.send(json.dumps(sub))
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                frame = await asyncio.wait_for(ws.recv(), timeout=remaining)
            except asyncio.TimeoutError:
                break
            try:
                data = json.loads(frame)
            except (TypeError, ValueError):
                continue
            if isinstance(data, dict) and data.get("error"):
                raise RuntimeError(f"AIS stream error: {data['error']}")
            if isinstance(data, dict):
                out.append(data)
    return out


def sample(url: str, api_key: str | None, ports: list[Port], seconds: int) -> tuple[list[Position], list[Static]]:
    raw = asyncio.run(_listen(url, subscription(api_key, ports), seconds))
    positions, statics = [], []
    for msg in raw:
        rec = parse_message(msg)
        if isinstance(rec, Position):
            positions.append(rec)
        elif isinstance(rec, Static):
            statics.append(rec)
    log.info("AIS sample: %d messages, %d positions, %d static", len(raw), len(positions), len(statics))
    return positions, statics


# --- REST snapshot -------------------------------------------------------------------------------
# GET {base}/v1/vessels?bbox=minLat,minLon,maxLat,maxLon returns a GeoJSON FeatureCollection of the
# vessels heard in the last ~30 minutes, with dimensions and IMO once their static data is known.

REST_BASE = "https://ais.openwaters.io"
USER_AGENT = "port-logbook/0.1 (+https://github.com/aykutkorkmaz/AyKuT)"


def _first(props: dict, *keys):
    for k in keys:
        if props.get(k) not in (None, ""):
            return props[k]
    return None


def parse_feature(feature: dict) -> tuple[Position | None, Static | None]:
    props = feature.get("properties") or {}
    mmsi = props.get("mmsi")
    if not mmsi:
        return None, None
    mmsi = int(mmsi)
    pos = None
    geom = feature.get("geometry") or {}
    coords = geom.get("coordinates") if geom.get("type") == "Point" else None
    if coords and len(coords) >= 2:
        pos = Position(
            mmsi=mmsi, ts=parse_time(_first(props, "seen", "time", "timestamp")), lat=float(coords[1]),
            lon=float(coords[0]), sog_kn=_num(props.get("sog"), invalid=102.3),
            cog_deg=_num(props.get("cog"), invalid=360), nav_status=props.get("nav_status"),
            ship_name=_clean(props.get("name")),
        )
    length, beam = _num(props.get("length")), _num(props.get("beam"))
    imo = _first(props, "imo", "imo_number")
    static = None
    if length or beam or imo or props.get("type") is not None:
        static = Static(
            mmsi=mmsi, imo=int(imo) if imo and str(imo).isdigit() and int(imo) > 0 else None,
            name=_clean(props.get("name")), call_sign=_clean(_first(props, "callsign", "call_sign")),
            ais_ship_type=props.get("type"), length_m=length or None, beam_m=beam or None,
            max_draught_m=_num(props.get("draught")) or None,
        )
    return pos, static


def snapshot(api_key: str | None, ports: list[Port], base: str = REST_BASE,
             timeout: int = 30) -> tuple[list[Position], list[Static]]:
    import requests

    headers = {"User-Agent": USER_AGENT, "Accept": "application/geo+json, application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    positions, statics = [], []
    for p in ports:
        bbox = f"{p.zone.min_lat},{p.zone.min_lon},{p.zone.max_lat},{p.zone.max_lon}"
        resp = requests.get(f"{base}/v1/vessels", params={"bbox": bbox}, headers=headers, timeout=timeout)
        resp.raise_for_status()
        features = resp.json().get("features") or []
        if features:
            log.info("snapshot %s: %d vessels; property keys: %s", p.port_id, len(features),
                     sorted((features[0].get("properties") or {}).keys()))
        for f in features:
            pos, st = parse_feature(f)
            if pos:
                positions.append(pos)
            if st:
                statics.append(st)
    return positions, statics


def vessel_detail(mmsi: int, api_key: str | None, base: str = REST_BASE, timeout: int = 30) -> dict:
    """GET {base}/v1/vessels/{mmsi}: last report plus static data (IMO, destination) and particulars."""
    import requests

    headers = {"User-Agent": USER_AGENT, "Accept": "application/geo+json, application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    resp = requests.get(f"{base}/v1/vessels/{int(mmsi):09d}", headers=headers, timeout=timeout)
    resp.raise_for_status()
    return resp.json()


def parse_detail(payload: dict) -> dict:
    """Pick IMO and particulars out of a vessel detail response; unknown shapes give {}."""
    props = payload.get("properties") or {}
    out: dict = {}
    imo = _first(props, "imo", "imo_number")
    if imo and str(imo).isdigit() and 1000000 <= int(imo) <= 9999999:
        out["imo"] = int(imo)
    part = props.get("particulars") or {}
    gt = _first(part, "gross_tonnage", "gt", "tonnage_gross", "grossTonnage")
    if isinstance(gt, dict):
        gt = gt.get("value")
    if _num(gt):
        out["gross_tonnage"] = _num(gt)
    year = _first(part, "year_built", "built", "year")
    if year and str(year)[:4].isdigit():
        out["year_built"] = int(str(year)[:4])
    return out
