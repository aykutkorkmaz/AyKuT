from datetime import datetime, timezone

from logbook.ais import Position, Static, parse_message, parse_time, subscription
from logbook.config import load_ports


def test_parse_position_report():
    raw = {
        "MessageType": "PositionReport",
        "MetaData": {"MMSI": 255805000, "ShipName": "MSC ORCHESTRA   ", "latitude": 38.444, "longitude": 27.15,
                     "time_utc": "2026-12-15 07:05:12.123456789 +0000 UTC"},
        "Message": {"PositionReport": {"Latitude": 38.444, "Longitude": 27.15, "Sog": 0.1, "Cog": 360,
                                       "NavigationalStatus": 5, "UserID": 255805000}},
    }
    rec = parse_message(raw)
    assert isinstance(rec, Position)
    assert rec.mmsi == 255805000 and rec.ship_name == "MSC ORCHESTRA"
    assert rec.cog_deg is None  # 360 = not available
    assert rec.ts == datetime(2026, 12, 15, 7, 5, 12, 123456, tzinfo=timezone.utc)


def test_parse_static():
    raw = {
        "MessageType": "ShipStaticData",
        "MetaData": {"MMSI": 255805000, "ShipName": "MSC ORCHESTRA"},
        "Message": {"ShipStaticData": {"ImoNumber": 9320087, "CallSign": "CQAB@@", "Name": "MSC ORCHESTRA@@",
                                       "Type": 60, "Dimension": {"A": 200, "B": 94, "C": 16, "D": 16},
                                       "MaximumStaticDraught": 8.2}},
    }
    rec = parse_message(raw)
    assert isinstance(rec, Static)
    assert rec.imo == 9320087 and rec.length_m == 294 and rec.beam_m == 32 and rec.name == "MSC ORCHESTRA"
    assert rec.call_sign == "CQAB"


def test_invalid_messages_are_skipped():
    assert parse_message({"MessageType": "PositionReport", "MetaData": {}, "Message": {}}) is None
    assert parse_message({"MessageType": "UnknownType", "MetaData": {"MMSI": 1}, "Message": {}}) is None


def test_subscription_uses_port_zones():
    sub = subscription("KEY", load_ports())
    assert sub["APIKey"] == "KEY"
    assert sub["BoundingBoxes"][0] == [[38.38, 26.95], [38.50, 27.20]]


def test_parse_time_iso():
    assert parse_time("2026-12-15T10:00:00Z").hour == 10


def test_parse_geojson_feature():
    from logbook.ais import parse_feature

    f = {"type": "Feature", "geometry": {"type": "Point", "coordinates": [27.0713, 38.4316]},
         "properties": {"mmsi": 372497000, "name": "MSC ORCHESTRA", "type": 60, "sog": 12, "cog": 251,
                        "nav_status": 0, "seen": "2026-12-15T13:33:58Z", "length": 294, "beam": 32,
                        "imo": 9320099, "callsign": "3EJF3", "draught": 7.9}}
    pos, st = parse_feature(f)
    assert pos.lat == 38.4316 and pos.lon == 27.0713 and pos.sog_kn == 12
    assert pos.ts.hour == 13
    assert st.imo == 9320099 and st.length_m == 294 and st.call_sign == "3EJF3"


def test_parse_detail():
    from logbook.ais import parse_detail

    out = parse_detail({"properties": {"imo": 9320099, "particulars": {"gross_tonnage": 92409, "year_built": 2007}}})
    assert out == {"imo": 9320099, "gross_tonnage": 92409.0, "year_built": 2007}
    assert parse_detail({"properties": {"imo": 1234}}) == {}
