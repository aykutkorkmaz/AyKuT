# Port vessel logbook

An automated, hourly logbook of ship calls at ports, starting with the Izmir (Alsancak) cruise port.
For every call it records the ship, its specifications, when it was first seen, when it berthed and left,
and an estimate of its energy use and emissions (CO2, NOx, SOx, PM, CO, CH4, N2O) in and around the port.
Everything runs on free services and open data.

> **Türkçe özet:** Bu depo, limanlara gelen gemilerin saatlik ve otomatik bir seyir defterini tutar. İlk liman
> İzmir Alsancak kruvaziyer limanıdır. Ücretsiz AIS verisiyle her liman ziyareti (geliş, rıhtımda kalış, ayrılış),
> gemi özellikleri ve IMO yöntemine göre enerji ve emisyon tahmini bir Postgres veritabanına yazılır. Sonuçlar
> Google Sheets'e ve bir gösterge paneline aktarılır. Kurulum adımları aşağıdadır.

## How it works

```
GitHub Actions (a run starts every hour and polls for 55 minutes)
  └─ python -m logbook hourly --loop-minutes 55 --interval 60
       1. once a minute, take a snapshot of every vessel inside each port's zone
       2. store positions (thinned, see below) and AIS ship data (name, type, length, beam)
       3. look up gross tonnage, build year and flag on Wikidata by IMO number (once a month per ship)
       4. open, extend and close port calls; find berth arrival and departure
       5. estimate energy and emissions for each call
       6. write the "Logbook" and "Yearly by ship" tabs of a Google Sheet
Supabase Postgres (free)  ← tables: ports, vessels, positions, port_calls, call_emissions
                            views: v_logbook, v_yearly_ship_port  → Looker Studio dashboard
```

The port list is [`config/ports.csv`](config/ports.csv). Adding a port means adding one row: a zone box
(approach, anchorage and berth), a berth box, and the minimum ship length to log (0 = every vessel,
including ferries, tugs and small craft). Izmir's boxes are approximate and should be checked on a map.

## Data sources and their terms

| Source | Used for | Terms |
| --- | --- | --- |
| [Open Waters AIS](https://openwaters.io/ais/) (aisstream-compatible `/v0` stream) | Positions and AIS ship data | Free personal token. Commercial use needs a paid plan or a contributing receiver. Confirm the terms for academic publication. |
| [Wikidata](https://www.wikidata.org/) | Gross tonnage, build year, flag, link to the English Wikipedia article | CC0 |
| [Wikipedia](https://en.wikipedia.org/) ship infobox | Installed power and service speed, when the article states them | CC BY-SA |
| [`data/vessel_overrides.csv`](data/vessel_overrides.csv) | Checked specs (main engine kW, design speed, gross tonnage) | Your own entries, with their source |

aisstream.io is not used because it shuts down on 31 December 2026; any aisstream-compatible stream can be
set with `AIS_WS_URL`. Published cruise schedules (e.g. CruiseMapper) are **not** crawled: CruiseMapper's
terms forbid automated collection without written consent. The logbook uses actual AIS movements instead.

## Emissions method

Bottom-up, per AIS interval, following the ICCT 2017 global shipping method and the Fourth IMO GHG Study 2020
(see [`logbook/emissions.py`](logbook/emissions.py)):

- **Phase** per point: berth or anchor (< 1 kn), manoeuvring (1–5 kn, or faster within 5 nm of the berth),
  at sea. AIS status "moored" / "at anchor" refines the stopped case.
- **Main engine:** load = (speed / design speed)³ × 1.10 weather × 1.07 fouling × 0.85 draught, max 0.98;
  off at berth and anchor. Needs installed power and design speed, so it is left empty until they are known.
- **Auxiliary engines and boilers:** kW by ship class, size and phase from
  [`data/aux_boiler_power.csv`](data/aux_boiler_power.csv) (ICCT 2017, Appendices C and D). Classes come from
  the AIS ship type: cruise, passenger ferry, general cargo, tug, yacht and other service craft. Ferries
  without a known gross tonnage and cargo ships (whose bins are in deadweight) are binned by length; the
  call's notes say so. Fishing vessels and tankers are not classified yet.
- **Emission factors:** g/kWh per engine from [`data/emission_factors.csv`](data/emission_factors.csv);
  SOx × 0.2 and PM × 0.206 from 2020 for 0.5% sulphur fuel.

Known limits, to state in any publication: only observed time is counted (the approach before the first AIS
point is missed); hourly 4-minute samples give berth times to about ±1 hour; low-load correction factors,
diesel-electric plants, shore power and local 0.1% sulphur rules at berth are not modelled yet; the auxiliary
power table should be updated to the Fourth IMO GHG Study's Table 17 values.

## Setup

1. **Database:** create a free project at [supabase.com](https://supabase.com). Copy its Postgres connection
   string; use the *session pooler* string, because GitHub's runners connect over IPv4.
2. **AIS token:** get a free personal token at [openwaters.io/ais/token](https://openwaters.io/ais/token/).
3. **GitHub secrets** (Settings → Secrets and variables → Actions): `DATABASE_URL`, `AIS_API_KEY`.
4. **Google Sheet (optional):** create a Google Cloud service account, download its JSON key, share the sheet
   with the service account's e-mail as editor, then add secrets `GOOGLE_SHEET_ID` (the ID in the sheet's URL)
   and `GOOGLE_SERVICE_ACCOUNT_JSON` (the whole JSON key).
5. **Start:** Actions → "Hourly logbook run" → *Run workflow*. Tables are created on the first run.
6. **Dashboard:** in [Looker Studio](https://lookerstudio.google.com), add a PostgreSQL data source with the
   Supabase details and pick `v_logbook` and `v_yearly_ship_port`, or use the Google Sheet as the source.

The repository is public, so GitHub Actions minutes are free. Secrets stay private, and the logbook data lives
in the database, not in the repository.

## Collection frequency and storage

AISHub, the main source for the Aegean, refreshes about once a minute, so one poll a minute is the useful
maximum. To keep the free 500 MB database enough, a position is stored only when the vessel moved 50 m,
changed speed by 1 kn or its status, or 10 minutes passed. Raw positions are kept 60 days
(`KEEP_POSITIONS_DAYS`); port calls and emissions are kept for good. GitHub can start scheduled runs late,
so a few minutes an hour may be missed; an always-on server avoids that.

## Archive

Nothing is deleted before it is archived. `python -m logbook export --out archive --mark` writes one
compressed CSV per UTC day (`positions/YYYY/MM/positions_YYYY-MM-DD.csv.gz`) plus full copies of the
ports, vessels, port_calls and call_emissions tables, and records the last archived day. The hourly job deletes
raw positions only when they are both older than `KEEP_POSITIONS_DAYS` and already archived; until then it
keeps them and logs a warning.

The **Daily archive** workflow does this every night at 03:30 Istanbul time and saves the files to a private
repository (`AyKuT-archive` by default, or the `ARCHIVE_REPO` variable). It needs the secret `ARCHIVE_TOKEN`:
a fine-grained GitHub token with "Contents: read and write" on that repository only. To keep a copy on your
computer, clone the archive repository once and `git pull` from time to time, or download it as a ZIP.

## Coverage test

Free AIS coverage of Izmir Bay is not guaranteed. After a week of hourly runs:

```
DATABASE_URL=... python -m logbook coverage --days 7
```

prints ships, positions and hours with data per day. Compare it with known cruise calls; if ships are missed,
an own receiver in Izmir is the fix.

## Development

```
pip install -r requirements-dev.txt
python -m pytest -q
DATABASE_URL=postgresql://... python -m logbook hourly --seconds 60
```
