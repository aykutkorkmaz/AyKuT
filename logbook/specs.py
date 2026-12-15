"""Ship specifications beyond AIS: Wikidata (CC0) lookup by IMO number, plus manual overrides."""
from __future__ import annotations

import logging
import re

import requests

log = logging.getLogger(__name__)

WIKIDATA_SPARQL = "https://query.wikidata.org/sparql"
USER_AGENT = "port-logbook/0.1 (open research project; https://github.com/aykutkorkmaz/AyKuT)"

QUERY = """
SELECT ?item ?itemLabel ?gt ?length ?beam ?inception ?flagLabel ?article WHERE {
  ?item wdt:P458 "%s" .
  OPTIONAL { ?article schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> . }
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
    if val("article"):
        out["wikipedia"] = val("article")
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


WIKIPEDIA_API = "https://en.wikipedia.org/w/api.php"
_NUM = r"(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)"


def _to_float(text: str) -> float:
    return float(text.replace(",", ""))


def _infobox_field(wikitext: str, name: str) -> str | None:
    m = re.search(r"^\s*\|\s*" + name + r"\s*=(.*)$", wikitext, flags=re.MULTILINE | re.IGNORECASE)
    return m.group(1).strip() if m and m.group(1).strip() else None


def power_kw_from_text(text: str) -> float | None:
    """Largest installed power stated in an infobox field, in kW ('4 x 8,400 kW', '{{convert|36|MW|hp}}')."""
    vals = []
    for count, num, unit in re.findall(r"(?:(\d+)\s*[×x]\s*)?" + _NUM + r"\s*(?:\|\s*)?(MW|kW)\b", text):
        kw = _to_float(num) * (1000 if unit == "MW" else 1)
        vals.append(kw * (int(count) if count else 1))
    return max(vals) if vals else None


def speed_kn_from_text(text: str) -> float | None:
    """Service speed if marked, else the first speed in knots."""
    found = re.findall(_NUM + r"\s*(?:\|\s*)?(?:kn|knots?)\b(?:[^;<]*?\b(service|cruising|max|maximum|top)\b)?",
                       text, flags=re.IGNORECASE)
    if not found:
        return None
    for num, tag in found:
        if tag.lower() in ("service", "cruising"):
            return _to_float(num)
    return _to_float(found[0][0])


def parse_ship_infobox(wikitext: str) -> dict:
    out = {}
    power = _infobox_field(wikitext, r"Ship\s+power")
    if power and (kw := power_kw_from_text(power)):
        out["main_engine_kw"] = kw
    speed = _infobox_field(wikitext, r"Ship\s+speed")
    if speed and (kn := speed_kn_from_text(speed)):
        out["design_speed_kn"] = kn
    return out


def wikipedia_specs(article_url: str, timeout: int = 30) -> dict:
    title = article_url.rsplit("/wiki/", 1)[-1]
    try:
        resp = requests.get(
            WIKIPEDIA_API, params={"action": "parse", "page": requests.utils.unquote(title), "prop": "wikitext",
                                   "format": "json", "formatversion": 2, "redirects": 1},
            headers={"User-Agent": USER_AGENT}, timeout=timeout,
        )
        resp.raise_for_status()
        return parse_ship_infobox(resp.json().get("parse", {}).get("wikitext", ""))
    except (requests.RequestException, ValueError) as exc:
        log.warning("Wikipedia lookup failed for %s: %s", article_url, exc)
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
