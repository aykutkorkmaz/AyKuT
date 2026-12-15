"""PostgreSQL access (Supabase or any Postgres)."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from .ais import Position, Static
from .calls import Call, Point
from .config import ROOT, Port

SCHEMA = ROOT / "db" / "schema.sql"


def connect(url: str) -> psycopg.Connection:
    return psycopg.connect(url, row_factory=dict_row, autocommit=False)


def init_schema(conn, path: Path = SCHEMA) -> None:
    conn.execute(path.read_text(encoding="utf-8"))
    conn.commit()


def sync_ports(conn, ports: list[Port]) -> None:
    for p in ports:
        conn.execute(
            """INSERT INTO ports (port_id, name, country, active, zone_min_lat, zone_min_lon, zone_max_lat,
                   zone_max_lon, berth_min_lat, berth_min_lon, berth_max_lat, berth_max_lon, min_length_m, notes)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (port_id) DO UPDATE SET name=EXCLUDED.name, country=EXCLUDED.country,
                   active=EXCLUDED.active, zone_min_lat=EXCLUDED.zone_min_lat, zone_min_lon=EXCLUDED.zone_min_lon,
                   zone_max_lat=EXCLUDED.zone_max_lat, zone_max_lon=EXCLUDED.zone_max_lon,
                   berth_min_lat=EXCLUDED.berth_min_lat, berth_min_lon=EXCLUDED.berth_min_lon,
                   berth_max_lat=EXCLUDED.berth_max_lat, berth_max_lon=EXCLUDED.berth_max_lon,
                   min_length_m=EXCLUDED.min_length_m, notes=EXCLUDED.notes""",
            (p.port_id, p.name, p.country, p.active, p.zone.min_lat, p.zone.min_lon, p.zone.max_lat,
             p.zone.max_lon, p.berth.min_lat, p.berth.min_lon, p.berth.max_lat, p.berth.max_lon,
             p.min_length_m, p.notes),
        )
    conn.commit()


def port_for(lat: float, lon: float, ports: list[Port]) -> Port | None:
    for p in ports:
        if p.zone.contains(lat, lon):
            return p
    return None


def insert_positions(conn, positions: list[Position], ports: list[Port]) -> int:
    n = 0
    with conn.cursor() as cur:
        for pos in positions:
            port = port_for(pos.lat, pos.lon, ports)
            if port is None:
                continue
            cur.execute(
                """INSERT INTO positions (mmsi, ts, lat, lon, sog_kn, cog_deg, nav_status, port_id)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                (pos.mmsi, pos.ts, pos.lat, pos.lon, pos.sog_kn, pos.cog_deg, pos.nav_status, port.port_id),
            )
            n += cur.rowcount
            if pos.ship_name:
                cur.execute(
                    """INSERT INTO vessels (mmsi, name, specs_source) VALUES (%s,%s,'ais')
                       ON CONFLICT (mmsi) DO UPDATE SET name = COALESCE(vessels.name, EXCLUDED.name)""",
                    (pos.mmsi, pos.ship_name),
                )
    conn.commit()
    return n


def last_positions(conn, since_hours: int = 2) -> dict[int, Position]:
    """Latest stored position per vessel, to seed position thinning."""
    rows = conn.execute(
        """SELECT DISTINCT ON (mmsi) mmsi, ts, lat, lon, sog_kn, cog_deg, nav_status FROM positions
           WHERE ts > now() - make_interval(hours => %s) ORDER BY mmsi, ts DESC""",
        (since_hours,),
    ).fetchall()
    return {r["mmsi"]: Position(r["mmsi"], r["ts"], r["lat"], r["lon"], r["sog_kn"], r["cog_deg"], r["nav_status"])
            for r in rows}


def delete_old_positions(conn, keep_days: int) -> int:
    """Raw positions older than keep_days are dropped, but only days already archived
    (archive_state); calls and emissions are kept for good. Positions of open calls are kept."""
    cur = conn.execute(
        """DELETE FROM positions p WHERE p.ts < now() - make_interval(days => %s)
             AND p.ts < (SELECT a.archived_until + 1 FROM archive_state a WHERE a.name = 'positions')
             AND NOT EXISTS (SELECT 1 FROM port_calls c WHERE c.status = 'open' AND c.mmsi = p.mmsi
                             AND c.port_id = p.port_id AND p.ts >= c.first_seen)""",
        (keep_days,),
    )
    conn.commit()
    return cur.rowcount


def unarchived_old_positions(conn, keep_days: int) -> int:
    row = conn.execute(
        """SELECT count(*) AS n FROM positions WHERE ts < now() - make_interval(days => %s)
             AND ts >= COALESCE((SELECT archived_until + 1 FROM archive_state WHERE name = 'positions'),
                                '-infinity'::timestamptz)""",
        (keep_days,),
    ).fetchone()
    return row["n"]


def upsert_static(conn, statics: list[Static]) -> None:
    with conn.cursor() as cur:
        for s in statics:
            cur.execute(
                """INSERT INTO vessels (mmsi, imo, name, call_sign, ais_ship_type, length_m, beam_m, max_draught_m,
                                        specs_source)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'ais')
                   ON CONFLICT (mmsi) DO UPDATE SET
                     imo = COALESCE(EXCLUDED.imo, vessels.imo),
                     name = COALESCE(EXCLUDED.name, vessels.name),
                     call_sign = COALESCE(EXCLUDED.call_sign, vessels.call_sign),
                     ais_ship_type = COALESCE(EXCLUDED.ais_ship_type, vessels.ais_ship_type),
                     length_m = COALESCE(EXCLUDED.length_m, vessels.length_m),
                     beam_m = COALESCE(EXCLUDED.beam_m, vessels.beam_m),
                     max_draught_m = COALESCE(EXCLUDED.max_draught_m, vessels.max_draught_m),
                     updated_at = now()""",
                (s.mmsi, s.imo, s.name, s.call_sign, s.ais_ship_type, s.length_m, s.beam_m, s.max_draught_m),
            )
    conn.commit()


def vessels_missing_imo(conn, limit: int = 20) -> list[dict]:
    """Long-enough vessels seen in a port whose IMO is still unknown and not looked up recently."""
    return conn.execute(
        """SELECT DISTINCT v.mmsi FROM vessels v JOIN positions p USING (mmsi) JOIN ports o USING (port_id)
           WHERE v.imo IS NULL AND v.length_m >= o.min_length_m
             AND (v.specs_checked_at IS NULL OR v.specs_checked_at < now() - interval '7 days')
           LIMIT %s""",
        (limit,),
    ).fetchall()


def set_imo(conn, mmsi: int, imo: int | None) -> None:
    if imo:
        conn.execute("UPDATE vessels SET imo=%s, updated_at=now() WHERE mmsi=%s", (imo, mmsi))
    else:
        conn.execute("UPDATE vessels SET specs_checked_at=now() WHERE mmsi=%s", (mmsi,))


def vessels_needing_specs(conn, recheck_days: int = 30, missing_power_days: int = 3,
                          override_imos: list[int] | None = None) -> list[dict]:
    """Vessels with an IMO whose specs were never looked up, are old, lack engine power (retried every
    few days), or have a manual override row that is not applied yet."""
    return conn.execute(
        """SELECT * FROM vessels WHERE imo IS NOT NULL AND (
               specs_checked_at IS NULL
            OR specs_checked_at < now() - make_interval(days => %s)
            OR (main_engine_kw IS NULL AND specs_checked_at < now() - make_interval(days => %s))
            OR (imo = ANY(%s) AND specs_source IS DISTINCT FROM 'override'))""",
        (recheck_days, missing_power_days, override_imos or []),
    ).fetchall()


def update_vessel(conn, mmsi: int, fields: dict) -> None:
    allowed = {"name", "gross_tonnage", "main_engine_kw", "design_speed_kn", "ship_class", "year_built", "flag",
               "specs_source", "length_m", "beam_m"}
    fields = {k: v for k, v in fields.items() if k in allowed and v is not None}
    sets = ", ".join(f"{k} = %s" for k in fields)
    sql = f"UPDATE vessels SET {sets + ', ' if sets else ''}specs_checked_at = now(), updated_at = now() WHERE mmsi = %s"
    conn.execute(sql, (*fields.values(), mmsi))


def vessels_with_positions(conn, port: Port) -> list[dict]:
    """Vessels long enough to log, with positions in this port that are newer than their latest call."""
    return conn.execute(
        """SELECT DISTINCT v.* FROM positions p JOIN vessels v USING (mmsi)
           WHERE p.port_id = %s AND COALESCE(v.length_m, 0) >= %s
             AND p.ts > COALESCE((SELECT max(last_seen) FROM port_calls c
                                  WHERE c.port_id = p.port_id AND c.mmsi = p.mmsi), '-infinity')""",
        (port.port_id, port.min_length_m),
    ).fetchall()


def open_call(conn, port_id: str, mmsi: int) -> Call | None:
    row = conn.execute(
        "SELECT * FROM port_calls WHERE port_id=%s AND mmsi=%s AND status='open' ORDER BY first_seen DESC LIMIT 1",
        (port_id, mmsi),
    ).fetchone()
    if not row:
        return None
    return Call(port_id=row["port_id"], mmsi=row["mmsi"], first_seen=row["first_seen"], last_seen=row["last_seen"],
                arrival_berth=row["arrival_berth"], departure_berth=row["departure_berth"], status=row["status"],
                n_positions=row["n_positions"], call_id=row["call_id"])


def open_calls(conn, port_id: str) -> list[Call]:
    rows = conn.execute("SELECT mmsi FROM port_calls WHERE port_id=%s AND status='open'", (port_id,)).fetchall()
    return [c for r in rows if (c := open_call(conn, port_id, r["mmsi"]))]


def positions(conn, port_id: str, mmsi: int, after: datetime | None = None,
              until: datetime | None = None) -> list[Point]:
    rows = conn.execute(
        """SELECT ts, lat, lon, sog_kn, nav_status FROM positions
           WHERE port_id=%s AND mmsi=%s AND ts > COALESCE(%s, '-infinity'::timestamptz)
             AND ts <= COALESCE(%s, 'infinity'::timestamptz) ORDER BY ts""",
        (port_id, mmsi, after, until),
    ).fetchall()
    return [Point(r["ts"], r["lat"], r["lon"], r["sog_kn"], r["nav_status"]) for r in rows]


def save_call(conn, call: Call) -> int:
    if call.call_id is None:
        row = conn.execute(
            """INSERT INTO port_calls (port_id, mmsi, first_seen, arrival_berth, departure_berth, last_seen, status,
                                       n_positions) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING call_id""",
            (call.port_id, call.mmsi, call.first_seen, call.arrival_berth, call.departure_berth, call.last_seen,
             call.status, call.n_positions),
        ).fetchone()
        call.call_id = row["call_id"]
    else:
        conn.execute(
            """UPDATE port_calls SET arrival_berth=%s, departure_berth=%s, last_seen=%s, status=%s, n_positions=%s,
                   updated_at=now() WHERE call_id=%s""",
            (call.arrival_berth, call.departure_berth, call.last_seen, call.status, call.n_positions, call.call_id),
        )
    return call.call_id


def save_emissions(conn, call_id: int, method_version: str, res) -> None:
    kg = res.pollutants_kg
    conn.execute(
        """INSERT INTO call_emissions (call_id, method_version, hours_at_sea, hours_manoeuvring, hours_anchor,
               hours_berth, main_kwh, aux_kwh, boiler_kwh, co2_kg, ch4_kg, n2o_kg, co_kg, nox_kg, sox_kg, pm_kg, notes)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT (call_id) DO UPDATE SET method_version=EXCLUDED.method_version,
               hours_at_sea=EXCLUDED.hours_at_sea, hours_manoeuvring=EXCLUDED.hours_manoeuvring,
               hours_anchor=EXCLUDED.hours_anchor, hours_berth=EXCLUDED.hours_berth, main_kwh=EXCLUDED.main_kwh,
               aux_kwh=EXCLUDED.aux_kwh, boiler_kwh=EXCLUDED.boiler_kwh, co2_kg=EXCLUDED.co2_kg,
               ch4_kg=EXCLUDED.ch4_kg, n2o_kg=EXCLUDED.n2o_kg, co_kg=EXCLUDED.co_kg, nox_kg=EXCLUDED.nox_kg,
               sox_kg=EXCLUDED.sox_kg, pm_kg=EXCLUDED.pm_kg, notes=EXCLUDED.notes, computed_at=now()""",
        (call_id, method_version, res.hours["at_sea"], res.hours["manoeuvring"], res.hours["anchor"],
         res.hours["berth"], res.main_kwh, res.aux_kwh, res.boiler_kwh, kg.get("CO2"), kg.get("CH4"), kg.get("N2O"),
         kg.get("CO"), kg.get("NOX"), kg.get("SOX"), kg.get("PM"), "; ".join(dict.fromkeys(res.notes)) or None),
    )


def prune_small_vessels(conn) -> int:
    """Drop stored positions of vessels known to be shorter than the port's logging limit."""
    cur = conn.execute(
        """DELETE FROM positions p USING vessels v, ports o
           WHERE p.mmsi = v.mmsi AND p.port_id = o.port_id AND v.length_m IS NOT NULL AND v.length_m < o.min_length_m"""
    )
    conn.commit()
    return cur.rowcount


def fetch_view(conn, view: str, where: str = "", params: tuple = ()) -> list[dict]:
    assert view in {"v_logbook", "v_yearly_ship_port"}
    return conn.execute(f"SELECT * FROM {view} {where}", params).fetchall()
