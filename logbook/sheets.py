"""Write the logbook and yearly totals to a Google Sheet (optional).

Needs GOOGLE_SHEET_ID and GOOGLE_SERVICE_ACCOUNT_JSON (the service account's JSON key, as a secret).
Share the sheet with the service account's e-mail address as an editor.
"""
from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal


def _cell(v):
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M UTC")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float):
        return round(v, 3)
    if isinstance(v, Decimal):
        return round(float(v), 3)
    return v


def to_table(rows: list[dict]) -> list[list]:
    if not rows:
        return [["no data yet"]]
    header = list(rows[0].keys())
    return [header] + [[_cell(r[k]) for k in header] for r in rows]


def write_tabs(sheet_id: str, service_account_json: str, tabs: dict[str, list[dict]]) -> None:
    import gspread

    gc = gspread.service_account_from_dict(json.loads(service_account_json))
    book = gc.open_by_key(sheet_id)
    existing = {ws.title: ws for ws in book.worksheets()}
    for title, rows in tabs.items():
        values = to_table(rows)
        ws = existing.get(title) or book.add_worksheet(title=title, rows=len(values) + 10, cols=len(values[0]) + 2)
        ws.clear()
        ws.update(values, "A1")
