"""Load the port list and the reference tables kept as CSV files in the repository."""
from __future__ import annotations

import csv
import math
import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"


@dataclass(frozen=True)
class Box:
    min_lat: float
    min_lon: float
    max_lat: float
    max_lon: float

    def contains(self, lat: float, lon: float) -> bool:
        return self.min_lat <= lat <= self.max_lat and self.min_lon <= lon <= self.max_lon

    @property
    def centre(self) -> tuple[float, float]:
        return (self.min_lat + self.max_lat) / 2, (self.min_lon + self.max_lon) / 2


@dataclass(frozen=True)
class Port:
    port_id: str
    name: str
    country: str
    active: bool
    zone: Box
    berth: Box
    min_length_m: float
    notes: str = ""

    def distance_to_berth_nm(self, lat: float, lon: float) -> float:
        clat, clon = self.berth.centre
        return haversine_nm(lat, lon, clat, clon)


def haversine_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r_nm = 3440.065
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r_nm * math.asin(math.sqrt(a))


def _truthy(value: str) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes", "y"}


def load_ports(path: Path | None = None, only_active: bool = True) -> list[Port]:
    path = path or CONFIG_DIR / "ports.csv"
    ports = []
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            port = Port(
                port_id=row["port_id"].strip(),
                name=row["name"].strip(),
                country=row.get("country", "").strip(),
                active=_truthy(row.get("active", "true")),
                zone=Box(*(float(row[f"zone_{k}"]) for k in ("min_lat", "min_lon", "max_lat", "max_lon"))),
                berth=Box(*(float(row[f"berth_{k}"]) for k in ("min_lat", "min_lon", "max_lat", "max_lon"))),
                min_length_m=float(row.get("min_length_m") or 0),
                notes=row.get("notes", ""),
            )
            if port.active or not only_active:
                ports.append(port)
    return ports


@dataclass(frozen=True)
class PowerRow:
    ship_class: str
    size_unit: str  # gt, dwt or none
    size_min: float
    size_max: float
    engine: str  # aux or boiler
    kw: dict  # phase -> kW


def load_aux_boiler_power(path: Path | None = None) -> list[PowerRow]:
    path = path or DATA_DIR / "aux_boiler_power.csv"
    rows = []
    with open(path, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            rows.append(PowerRow(
                ship_class=r["ship_class"], size_unit=r["size_unit"], size_min=float(r["size_min"]),
                size_max=float(r["size_max"]),
                engine=r["engine"],
                kw={"at_sea": float(r["at_sea_kw"]), "manoeuvring": float(r["manoeuvring_kw"]),
                    "berth": float(r["berth_kw"]), "anchor": float(r["anchor_kw"])},
            ))
    return rows


def load_emission_factors(path: Path | None = None) -> dict[str, dict[str, float]]:
    """pollutant -> {main, aux, boiler, post2020_scale} in g/kWh."""
    path = path or DATA_DIR / "emission_factors.csv"
    out = {}
    with open(path, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            out[r["pollutant"]] = {
                "main": float(r["main_g_per_kwh"]), "aux": float(r["aux_g_per_kwh"]),
                "boiler": float(r["boiler_g_per_kwh"]), "post2020_scale": float(r["post2020_scale"]),
            }
    return out


def load_vessel_overrides(path: Path | None = None) -> dict[int, dict]:
    """Manually checked specs keyed by IMO number. Empty cells are ignored."""
    path = path or DATA_DIR / "vessel_overrides.csv"
    out: dict[int, dict] = {}
    if not path.exists():
        return out
    with open(path, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if not r.get("imo"):
                continue
            vals = {}
            for key in ("gross_tonnage", "main_engine_kw", "design_speed_kn"):
                if r.get(key):
                    vals[key] = float(r[key])
            for key in ("name", "ship_class", "source"):
                if r.get(key):
                    vals[key] = r[key].strip()
            out[int(r["imo"])] = vals
    return out


@dataclass(frozen=True)
class Settings:
    database_url: str | None
    ais_ws_url: str
    ais_api_key: str | None
    listen_seconds: int
    close_gap_hours: float
    sheet_id: str | None
    google_service_account_json: str | None
    keep_positions_days: int


def settings_from_env() -> Settings:
    return Settings(
        database_url=os.environ.get("DATABASE_URL"),
        ais_ws_url=os.environ.get("AIS_WS_URL", "wss://ais.openwaters.io/v0/stream"),
        ais_api_key=os.environ.get("AIS_API_KEY"),
        listen_seconds=int(os.environ.get("AIS_LISTEN_SECONDS", "0")),
        close_gap_hours=float(os.environ.get("CALL_CLOSE_GAP_HOURS", "3")),
        sheet_id=os.environ.get("GOOGLE_SHEET_ID"),
        google_service_account_json=os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON"),
        keep_positions_days=int(os.environ.get("KEEP_POSITIONS_DAYS", "60")),
    )
