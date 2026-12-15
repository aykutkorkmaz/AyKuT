-- Port vessel logbook schema (PostgreSQL 14+). Safe to run repeatedly.

CREATE TABLE IF NOT EXISTS ports (
    port_id        text PRIMARY KEY,           -- e.g. TRIZM
    name           text NOT NULL,
    country        text,
    active         boolean NOT NULL DEFAULT true,
    zone_min_lat   double precision NOT NULL,  -- port zone: approach, anchorage, berth
    zone_min_lon   double precision NOT NULL,
    zone_max_lat   double precision NOT NULL,
    zone_max_lon   double precision NOT NULL,
    berth_min_lat  double precision NOT NULL,  -- berth area inside the zone
    berth_min_lon  double precision NOT NULL,
    berth_max_lat  double precision NOT NULL,
    berth_max_lon  double precision NOT NULL,
    min_length_m   double precision NOT NULL DEFAULT 0,  -- smaller ships (ferries, tugs) are not logged
    notes          text
);

CREATE TABLE IF NOT EXISTS vessels (
    mmsi             bigint PRIMARY KEY,
    imo              bigint,
    name             text,
    call_sign        text,
    ais_ship_type    integer,                  -- AIS type code (60-69 = passenger)
    length_m         double precision,
    beam_m           double precision,
    max_draught_m    double precision,
    gross_tonnage    double precision,
    main_engine_kw   double precision,
    design_speed_kn  double precision,
    ship_class       text,                     -- e.g. cruise; selects aux/boiler power table
    year_built       integer,
    flag             text,
    specs_source     text,                     -- ais / wikidata / override
    specs_checked_at timestamptz,              -- last external spec lookup
    updated_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS vessels_imo_idx ON vessels (imo);

CREATE TABLE IF NOT EXISTS positions (
    mmsi        bigint NOT NULL,
    ts          timestamptz NOT NULL,
    lat         double precision NOT NULL,
    lon         double precision NOT NULL,
    sog_kn      double precision,
    cog_deg     double precision,
    nav_status  integer,
    port_id     text REFERENCES ports(port_id),
    PRIMARY KEY (mmsi, ts)
);
CREATE INDEX IF NOT EXISTS positions_port_ts_idx ON positions (port_id, ts);

CREATE TABLE IF NOT EXISTS port_calls (
    call_id         bigserial PRIMARY KEY,
    port_id         text NOT NULL REFERENCES ports(port_id),
    mmsi            bigint NOT NULL,
    first_seen      timestamptz NOT NULL,      -- first AIS point inside the port zone
    arrival_berth   timestamptz,               -- first point stopped in the berth area
    departure_berth timestamptz,               -- last point stopped in the berth area
    last_seen       timestamptz NOT NULL,      -- last AIS point inside the port zone
    status          text NOT NULL DEFAULT 'open',  -- open / closed
    n_positions     integer NOT NULL DEFAULT 0,
    updated_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS port_calls_open_idx ON port_calls (port_id, mmsi) WHERE status = 'open';

CREATE TABLE IF NOT EXISTS call_emissions (
    call_id            bigint PRIMARY KEY REFERENCES port_calls(call_id) ON DELETE CASCADE,
    method_version     text NOT NULL,
    hours_at_sea       double precision,
    hours_manoeuvring  double precision,
    hours_anchor       double precision,
    hours_berth        double precision,
    main_kwh           double precision,       -- NULL when main engine power or design speed is unknown
    aux_kwh            double precision,
    boiler_kwh         double precision,
    co2_kg  double precision, ch4_kg double precision, n2o_kg double precision,
    co_kg   double precision, nox_kg double precision, sox_kg double precision,
    pm_kg   double precision,
    notes              text,
    computed_at        timestamptz NOT NULL DEFAULT now()
);

-- Logbook view: one row per call, ready for the spreadsheet and dashboard.
CREATE OR REPLACE VIEW v_logbook AS
SELECT c.call_id, c.port_id, p.name AS port_name, c.mmsi, v.imo, v.name AS ship_name,
       v.ship_class, v.gross_tonnage, v.length_m, v.beam_m,
       c.first_seen, c.arrival_berth, c.departure_berth, c.last_seen, c.status,
       e.hours_berth, e.hours_manoeuvring, e.hours_anchor, e.hours_at_sea,
       e.main_kwh, e.aux_kwh, e.boiler_kwh,
       e.co2_kg, e.nox_kg, e.sox_kg, e.pm_kg, e.ch4_kg, e.n2o_kg, e.co_kg, e.notes
FROM port_calls c
JOIN ports p USING (port_id)
LEFT JOIN vessels v USING (mmsi)
LEFT JOIN call_emissions e USING (call_id);

-- Yearly totals per ship and port.
CREATE OR REPLACE VIEW v_yearly_ship_port AS
SELECT date_part('year', first_seen)::int AS year, port_id, port_name, mmsi, imo, ship_name,
       count(*) AS calls,
       sum(hours_berth) AS hours_berth,
       sum(coalesce(main_kwh,0) + coalesce(aux_kwh,0) + coalesce(boiler_kwh,0)) AS energy_kwh,
       sum(co2_kg) / 1000 AS co2_t, sum(nox_kg) AS nox_kg, sum(sox_kg) AS sox_kg, sum(pm_kg) AS pm_kg
FROM v_logbook
GROUP BY 1, 2, 3, 4, 5, 6;

-- How far raw positions have been archived; positions are only deleted up to this date.
CREATE TABLE IF NOT EXISTS archive_state (
    name            text PRIMARY KEY,
    archived_until  date NOT NULL               -- last UTC day fully exported
);
