from logbook.specs import parse_wikidata, ship_class


def test_parse_wikidata():
    payload = {"results": {"bindings": [{
        "item": {"value": "http://www.wikidata.org/entity/Q123"},
        "gt": {"value": "92409"}, "length": {"value": "293.8"}, "beam": {"value": "32.2"},
        "inception": {"value": "2007-01-01T00:00:00Z"}, "flagLabel": {"value": "Panama"},
    }]}}
    out = parse_wikidata(payload)
    assert out["gross_tonnage"] == 92409 and out["length_m"] == 293.8 and out["year_built"] == 2007
    assert out["flag"] == "Panama"
    assert parse_wikidata({"results": {"bindings": []}}) == {}


def test_ship_class():
    assert ship_class(60, 92409, 294) == "cruise"
    assert ship_class(60, None, 80) == "ferry_pax"  # small passenger ship, e.g. a bay ferry
    assert ship_class(70, 50000, 200) == "general_cargo"
    assert ship_class(52, None, 30) == "service_tug"
    assert ship_class(37, None, 14) == "yacht"
    assert ship_class(30, None, 20) is None  # fishing: no table row yet
    assert ship_class(80, 50000, 200, override="cruise") == "cruise"


def test_parse_ship_infobox():
    from logbook.specs import parse_ship_infobox, power_kw_from_text, speed_kn_from_text

    text = """{{Infobox ship characteristics
| Ship power = {{convert|36|MW|hp|abbr=on}} combined
| Ship propulsion = Diesel-electric
| Ship speed = {{convert|21.7|kn}} (service); {{convert|23|kn}} (maximum)
}}"""
    out = parse_ship_infobox(text)
    assert out == {"main_engine_kw": 36000.0, "design_speed_kn": 21.7}
    assert power_kw_from_text("4 × 8,400 kW Wärtsilä") == 33600.0
    assert speed_kn_from_text("23 knots") == 23.0
    assert parse_ship_infobox("| Ship name = X") == {}
