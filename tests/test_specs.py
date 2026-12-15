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
