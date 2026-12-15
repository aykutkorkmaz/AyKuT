"""Export the database to compressed CSV files that can be kept forever (locally or in a private repo).

Layout under the output folder:
  positions/YYYY/MM/positions_YYYY-MM-DD.csv.gz   one file per UTC day, written once
  tables/vessels.csv.gz, port_calls.csv.gz, call_emissions.csv.gz, ports.csv.gz   full copies, refreshed
"""
from __future__ import annotations

import csv
import gzip
import logging
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

log = logging.getLogger(__name__)

TABLES = ("ports", "vessels", "port_calls", "call_emissions")


def _write_csv_gz(path: Path, cursor) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = [d.name for d in cursor.description]
    n = 0
    tmp = path.with_suffix(path.suffix + ".tmp")
    with gzip.open(tmp, "wt", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for row in cursor:
            w.writerow([row[c] if isinstance(row, dict) else row[i] for i, c in enumerate(cols)])
            n += 1
    tmp.replace(path)
    return n


def archived_until(conn) -> date | None:
    row = conn.execute("SELECT archived_until FROM archive_state WHERE name='positions'").fetchone()
    return row["archived_until"] if row else None


def export(conn, out_dir: Path, until: date | None = None, mark: bool = False) -> dict:
    """Write every whole UTC day not yet archived (up to `until`, default yesterday) and the full tables.
    With mark=True, records the last exported day so the database may delete those positions."""
    out_dir = Path(out_dir)
    until = until or (datetime.now(timezone.utc).date() - timedelta(days=1))
    done = archived_until(conn)
    if done is None:
        first = conn.execute("SELECT min(ts) AS t FROM positions").fetchone()["t"]
        start = first.astimezone(timezone.utc).date() if first else until + timedelta(days=1)
    else:
        start = done + timedelta(days=1)
    days = 0
    rows = 0
    day = start
    while day <= until:
        lo = datetime.combine(day, time.min, tzinfo=timezone.utc)
        cur = conn.execute(
            "SELECT * FROM positions WHERE ts >= %s AND ts < %s ORDER BY ts, mmsi", (lo, lo + timedelta(days=1)))
        rows += _write_csv_gz(out_dir / "positions" / f"{day:%Y}" / f"{day:%m}" / f"positions_{day}.csv.gz", cur)
        days += 1
        day += timedelta(days=1)
    for table in TABLES:
        _write_csv_gz(out_dir / "tables" / f"{table}.csv.gz", conn.execute(f"SELECT * FROM {table}"))
    if mark and days:
        conn.execute(
            """INSERT INTO archive_state (name, archived_until) VALUES ('positions', %s)
               ON CONFLICT (name) DO UPDATE SET archived_until = EXCLUDED.archived_until""", (until,))
        conn.commit()
    log.info("archived %d day(s), %d positions, to %s", days, rows, out_dir)
    return {"days": days, "positions": rows, "from": start, "until": until}
