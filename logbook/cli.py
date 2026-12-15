"""Command line: `python -m logbook <command>`.

  init-db     create or update the database tables and views
  hourly      sample AIS, update ship specs, port calls and emissions, refresh the Google Sheet
  coverage    print how many ships the AIS feed saw per port per day (for the coverage test)
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, timedelta, timezone

from . import ais, db, emissions, specs
from .calls import advance, close_if_stale
from .config import (load_aux_boiler_power, load_emission_factors, load_ports, load_vessel_overrides,
                     settings_from_env)

log = logging.getLogger("logbook")


def _need(value, name):
    if not value:
        sys.exit(f"Missing environment variable {name}")
    return value


def cmd_init_db(settings, _args) -> None:
    with db.connect(_need(settings.database_url, "DATABASE_URL")) as conn:
        db.init_schema(conn)
        db.sync_ports(conn, load_ports(only_active=False))
    log.info("database ready")


def fill_imo(conn, api_key) -> None:
    logged = False
    for row in db.vessels_missing_imo(conn):
        try:
            payload = ais.vessel_detail(row["mmsi"], api_key)
        except Exception as exc:
            log.warning("vessel detail failed for %s: %s", row["mmsi"], exc)
            continue
        if not logged:
            props = payload.get("properties") or {}
            log.info("vessel detail keys: %s; particulars keys: %s", sorted(props.keys()),
                     sorted((props.get("particulars") or {}).keys()))
            logged = True
        info = ais.parse_detail(payload)
        db.set_imo(conn, row["mmsi"], info.get("imo"))
        extra = {k: v for k, v in info.items() if k in ("gross_tonnage", "year_built")}
        if extra:  # keep specs_checked_at untouched so the Wikidata lookup still runs
            conn.execute("UPDATE vessels SET gross_tonnage=COALESCE(%s, gross_tonnage), "
                         "year_built=COALESCE(%s, year_built) WHERE mmsi=%s",
                         (extra.get("gross_tonnage"), extra.get("year_built"), row["mmsi"]))
    conn.commit()


def refresh_specs(conn, overrides: dict) -> None:
    for v in db.vessels_needing_specs(conn):
        fields = specs.wikidata_by_imo(v["imo"])
        source = "wikidata" if fields else v["specs_source"]
        ov = overrides.get(v["imo"], {})
        fields.update(ov)
        if ov:
            source = "override"
        gt = fields.get("gross_tonnage", v["gross_tonnage"])
        length = v["length_m"] or fields.get("length_m")
        fields["ship_class"] = specs.ship_class(v["ais_ship_type"], gt, length, ov.get("ship_class"))
        fields["specs_source"] = source
        # AIS dimensions stay the primary source for length and beam.
        if v["length_m"]:
            fields.pop("length_m", None)
        if v["beam_m"]:
            fields.pop("beam_m", None)
        db.update_vessel(conn, v["mmsi"], fields)
    conn.commit()


def process_port(conn, port, settings, power_table, factors, now) -> int:
    gap = timedelta(hours=settings.close_gap_hours)
    touched = []
    for v in db.vessels_with_positions(conn, port):
        current = db.open_call(conn, port.port_id, v["mmsi"])
        after = current.last_seen if current else None
        if current is None:
            last = conn.execute("SELECT max(last_seen) AS t FROM port_calls WHERE port_id=%s AND mmsi=%s",
                                (port.port_id, v["mmsi"])).fetchone()
            after = last["t"] if last else None
        pts = db.positions(conn, port.port_id, v["mmsi"], after=after)
        for call in advance(current, pts, port, v["mmsi"], gap):
            db.save_call(conn, call)
            touched.append((call, v))
    for call in db.open_calls(conn, port.port_id):
        if close_if_stale(call, now, gap):
            db.save_call(conn, call)
            row = conn.execute("SELECT * FROM vessels WHERE mmsi=%s", (call.mmsi,)).fetchone()
            touched.append((call, row or {}))
    for call, v in touched:
        pts = db.positions(conn, port.port_id, call.mmsi, after=call.first_seen - timedelta(seconds=1),
                           until=call.last_seen)
        cls = v.get("ship_class") or specs.ship_class(v.get("ais_ship_type"), v.get("gross_tonnage"), v.get("length_m"))
        if cls and not v.get("ship_class"):
            conn.execute("UPDATE vessels SET ship_class=%s WHERE mmsi=%s", (cls, call.mmsi))
        spec = emissions.VesselSpecs(gross_tonnage=v.get("gross_tonnage"), main_engine_kw=v.get("main_engine_kw"),
                                     design_speed_kn=v.get("design_speed_kn"), ship_class=cls)
        res = emissions.compute(pts, port, spec, power_table, factors, year=call.first_seen.year)
        db.save_emissions(conn, call.call_id, emissions.METHOD_VERSION, res)
    conn.commit()
    return len(touched)


def cmd_hourly(settings, args) -> None:
    ports = load_ports()
    now = datetime.now(timezone.utc)
    with db.connect(_need(settings.database_url, "DATABASE_URL")) as conn:
        db.init_schema(conn)
        db.sync_ports(conn, ports)
        if not args.skip_ais:
            seconds = args.seconds or settings.listen_seconds
            positions, statics = [], []
            try:
                positions, statics = ais.snapshot(settings.ais_api_key, ports)
            except Exception as exc:  # the stream below still runs
                log.warning("AIS snapshot failed: %s", exc)
            if seconds > 0:
                p2, s2 = ais.sample(settings.ais_ws_url, settings.ais_api_key, ports, seconds)
                positions += p2
                statics += s2
            db.upsert_static(conn, statics)
            stored = db.insert_positions(conn, positions, ports)
            log.info("stored %d new positions", stored)
        if not args.skip_ais:
            fill_imo(conn, settings.ais_api_key)
        refresh_specs(conn, load_vessel_overrides())
        pruned = db.prune_small_vessels(conn)
        if pruned:
            log.info("pruned %d positions of small vessels", pruned)
        power_table, factors = load_aux_boiler_power(), load_emission_factors()
        for port in ports:
            n = process_port(conn, port, settings, power_table, factors, now)
            log.info("%s: %d calls updated", port.port_id, n)
        if settings.sheet_id and settings.google_service_account_json:
            from .sheets import write_tabs

            year_start = datetime(now.year, 1, 1, tzinfo=timezone.utc)
            write_tabs(settings.sheet_id, settings.google_service_account_json, {
                "Logbook": db.fetch_view(conn, "v_logbook", "WHERE first_seen >= %s ORDER BY first_seen DESC",
                                         (year_start,)),
                "Yearly by ship": db.fetch_view(conn, "v_yearly_ship_port", "ORDER BY year DESC, co2_t DESC NULLS LAST"),
            })
            log.info("Google Sheet updated")


def cmd_coverage(settings, args) -> None:
    with db.connect(_need(settings.database_url, "DATABASE_URL")) as conn:
        rows = conn.execute(
            """SELECT port_id, date_trunc('day', ts) AS day, count(DISTINCT mmsi) AS ships, count(*) AS positions,
                      count(DISTINCT date_trunc('hour', ts)) AS hours_with_data
               FROM positions WHERE ts > now() - make_interval(days => %s)
               GROUP BY 1, 2 ORDER BY 1, 2""", (args.days,),
        ).fetchall()
    print("port_id,day,ships,positions,hours_with_data")
    for r in rows:
        print(f"{r['port_id']},{r['day']:%Y-%m-%d},{r['ships']},{r['positions']},{r['hours_with_data']}")


def main(argv=None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(prog="logbook")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init-db")
    h = sub.add_parser("hourly")
    h.add_argument("--seconds", type=int, help="how long to listen to the AIS stream")
    h.add_argument("--skip-ais", action="store_true", help="only reprocess stored data")
    c = sub.add_parser("coverage")
    c.add_argument("--days", type=int, default=7)
    args = parser.parse_args(argv)
    settings = settings_from_env()
    {"init-db": cmd_init_db, "hourly": cmd_hourly, "coverage": cmd_coverage}[args.command](settings, args)


if __name__ == "__main__":
    main()
