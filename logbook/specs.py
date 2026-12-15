"""Ship specifications beyond AIS: Wikidata (CC0) lookup by IMO number, plus manual overrides."""
from __future__ import annotations

import logging

import requests

log = logging.getLogger(__name__)

WIKIDATA_SPARQL = "https://query.wikidata.org/sparql"
USER_AGENT = "port-logbook/0.1 (open research project; https://github.com/aykutkorkmaz/AyKuT)"

QUERY = """
SELECT ?item ?itemLabel ?gt ?length ?beam ?inception ?flagLabel WHERE {
  ?item wdt:P458 "%s" .
  OPTIONAL { ?item wdt:P1093 ?gt . }
  OPTIONAL { ?item p:P2043/psn:P2043/wikibase:quantityAmount ?length . }
  OPTIONAL { ?item p:P2261/psn:P2261/wikibase:quantityAmount ?beam . }
  OPTIONAL { ?item wdt:P571 ?inception . }
  OPTIONAL { ?item wdt:P8047 ?flag . }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }
} LIMIT 1
"""


def parse_wikidata(payload: dict) -> dict:
    rows = payload.get("results", {}).get("bindings", [])
    if not rows:
        return {}
    r = rows[0]
    val = lambda k: r.get(k, {}).get("value")  # noqa: E731
    out: dict = {"wikidata": val("item")}
    for key, field in (("gt", "gross_tonnage"), ("length", "length_m"), ("beam", "beam_m")):
        if val(key):
            try:
                out[field] = float(val(key))
            except ValueError:
                pass
    if val("inception"):
        try:
            out["year_built"] = int(val("inception")[:4])
        except ValueError:
            pass
    if val("flagLabel"):
        out["flag"] = val("flagLabel")
    return out


def wikidata_by_imo(imo: int, timeout: int = 30) -> dict:
    try:
        resp = requests.get(
            WIKIDATA_SPARQL, params={"query": QUERY % int(imo), "format": "json"},
            headers={"User-Agent": USER_AGENT, "Accept": "application/sparql-results+json"}, timeout=timeout,
        )
        resp.raise_for_status()
        return parse_wikidata(resp.json())
    except (requests.RequestException, ValueError) as exc:
        log.warning("Wikidata lookup failed for IMO %s: %s", imo, exc)
        return {}


def ship_class(ais_ship_type: int | None, gross_tonnage: float | None, length_m: float | None,
               override: str | None = None) -> str | None:
    """Class used to pick auxiliary/boiler power (ICCT 2017 classes), from the AIS ship type.

    60-69 passenger: cruise when large (GT >= 10,000 or length >= 150 m), otherwise a passenger ferry.
    70-79 cargo: general cargo. 31, 32, 52 towing and tugs: tug. 36, 37 sailing and pleasure: yacht.
    33, 50-59 (except 52) dredgers, pilots, SAR, port tenders, law enforcement: other service craft.
    Fishing, tankers and the rest stay unclassified until a row in vessel_overrides.csv says otherwise."""
    if override:
        return override
    t = ais_ship_type
    if t is None:
        return None
    if 60 <= t <= 69:
        if (gross_tonnage or 0) >= 10000 or (length_m or 0) >= 150:
            return "cruise"
        return "ferry_pax"
    if 70 <= t <= 79:
        return "general_cargo"
    if t in (31, 32, 52):
        return "service_tug"
    if t in (36, 37):
        return "yacht"
    if t == 33 or 50 <= t <= 59:
        return "service_other"
    return None
