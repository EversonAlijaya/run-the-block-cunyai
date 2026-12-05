# Run the Block

Running and walking loops in New York City that pass fewer streets with police-reported
crashes, built from NYC Open Data. Every loop comes with the plain shortest loop of the same
length, so you can see the trade-off.

Team **The winners** (Borough of Manhattan Community College): Mamadou Bah, Everson Alijaya,
Behruz Tolibov and Luigui Sánchez Soca. 2nd CUNY AI Innovation Challenge, AI Data Science
track, theme CUNY Health & Public Good.

## Try it

- **Front page:** https://map-production-fa049268.up.railway.app
- **Map:** https://map-production-fa049268.up.railway.app/map.html
- **In ChatGPT, Claude or Gemini:** add the connector
  `https://route-api-production-7862de6f.up.railway.app/mcp` and ask "Plan a 5 km loop from
  Washington Square Park tonight" ([setup](docs/mcp.md))
- **API:** `POST /plan` on https://route-api-production-7862de6f.up.railway.app
  ([routing and AI](docs/routing-and-ai.md), [app contract](frontend/README.md))

Example (live, Dec 4, 2026): a 5 km loop from Washington Square Park after dark passed 9
injury crashes, against 54 on the shortest loop of the same length.

## What it does

- Scores every block by hour of day from two years of police-reported crashes (counting
  the ones that hurt pedestrians or cyclists), then plans a loop of the length you ask for
  that avoids high-scoring blocks.
- After dark, blocks with 311 broken-streetlight complaints count extra. NYPD violent-crime
  complaints count lightly (a quarter as much as crashes by day, half after dark), because
  they partly measure where police patrol.
- AI reads a typed request in any language ("5k desde Washington Square esta noche") and
  explains the route in plain words; a rules-only fallback answers when the AI is slow.
- Works on phones, follows the device's light or dark setting, and offers up to two other
  loops on different streets.

## What it can't do

It never calls a route safe. It counts only what was reported: crashes nobody reported are
missing, 311 reflects who reports, and crime complaints reflect policing. Streets (and so
routing) are loaded for Manhattan and Brooklyn so far. Privacy:
https://route-api-production-7862de6f.up.railway.app/privacy

Built with Python, FastAPI, Supabase (PostGIS), NetworkX, scikit-learn, Leaflet, Gemini and
OpenAI, and MCP; hosted on Railway.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Create a `.env` file in the project folder with your Supabase connection string. In Supabase,
click **Connect** and copy the **Session pooler** URI (the "Direct connection" one only works
on IPv6 networks and fails on most home and campus Wi-Fi). Put your database password in
place of `[YOUR-PASSWORD]`, without the brackets:

```
DATABASE_URL=postgresql://postgres.<project-ref>:<password>@aws-<n>-<region>.pooler.supabase.com:5432/postgres
```

PostGIS must be enabled (Database → Extensions → `postgis`). Check with `python test_db.py`.

## Data

Crashes, 311 complaints and crime cover all five boroughs and the last 2 years. Street
segments (and so routing and matching) are loaded for **Manhattan and Brooklyn** for now.

| Script | Table | What it loads |
| --- | --- | --- |
| `scripts/load_street_segments.py` | `street_segments` | Runnable street network from OpenStreetMap, one row per block, loaded one borough at a time |
| `scripts/load_crashes.py` | `crashes` | NYPD motor vehicle crashes, each matched to a street segment |
| `scripts/load_streetlights.py` | `streetlight_complaints` | 311 "Street Light Condition" complaints, each matched to a street segment |
| `scripts/load_running_tracks.py` | `running_tracks` | NYC Parks running tracks |
| `scripts/load_crime.py` | `crime_complaints` | NYPD complaints for violent crimes against a person (robbery, assault, sex crimes, murder) in outdoor public places, each matched to a street segment. No suspect or victim demographics are stored. These are *reported* complaints, so they partly reflect where policing is heavier. |

Load them in this order (the order only matters the first time):

```bash
python scripts/load_crashes.py
python scripts/load_streetlights.py
python scripts/load_crime.py
python scripts/load_street_segments.py Manhattan   # then Brooklyn, Queens, "The Bronx", "Staten Island"
python scripts/load_running_tracks.py
```

`load_crashes.py`, `load_streetlights.py`, `load_crime.py` and `load_running_tracks.py`
drop and rebuild their tables. `load_street_segments.py` replaces only the borough you name,
prints the database size after each borough, and stops before going over 400 MB (Supabase's
free plan allows 500 MB).

The database is shared by the team, so each loader marks the tables it creates (a table
comment: `Loaded by scripts/<loader>.py`) and refuses to drop or change a table with a
different mark. If you add a loader, use `drop_if_ours` / `mark_ours` from `scripts/common.py`
and give it its own table names.

Who can read what (each loader sets this up again whenever it rebuilds its table):

| Table | Website (public anon key) | Read-only team logins (`READ_ONLY_LOGINS`, e.g. Luigui's route planner) |
| --- | --- | --- |
| `crashes`, `streetlight_complaints`, `crime_complaints`, `map_points` | read only (`allow_public_read`) | read only |
| `street_segments`, `running_tracks` | no access (`allow_team_read`) | read only |

`map_points` holds each map layer as one ready-made list of points (`build_map_points` in
`scripts/common.py`), so the map loads a layer in one request. The crash, streetlight and crime
loaders rebuild their list at the end of every load, in the same transaction.

Row level security is on for every table, and nobody but the loaders can change data. A new
loader should call one of those two functions from `scripts/common.py` after CREATE TABLE:
Supabase otherwise gives the public roles some rights (such as TRUNCATE) on every new table.

### How the street network and matching work

- **Street segments** come from OpenStreetMap through OSMnx. They use OSMnx's walking filter,
  but keep streets tagged `sidewalk=separate` (most of Manhattan); otherwise Chambers St,
  7th Ave and others would be missing and only their unnamed sidewalks would remain.
  Sidewalks and crosswalks stay in too: many park paths and greenways (East River Esplanade,
  Brooklyn Bridge Promenade) only connect to the streets through them.
- **`segment_id`** is `"<smaller OSM node>-<larger OSM node>-<key>"`, so it stays the same when
  the data is reloaded. `is_street` is false for footpaths, sidewalks and stairs.
- **Matching:** each crash and complaint gets the `segment_id` of the nearest *street* (never
  a footpath or sidewalk, so a crash lands on the roadway and not the sidewalk beside it), and
  `segment_distance_m` records how far away it was. Points more than 100 m from every street
  keep `segment_id` empty: bad locations (311 puts every "HUDSON RIVER" complaint at one spot
  in the river), or a borough whose streets aren't loaded yet. Loading a borough's streets
  matches the crashes and complaints in it.
- The OpenStreetMap download is cached in `.cache/osmnx`. If the public Overpass servers are
  busy, the loader retries across mirrors.

## Analysis

| File | What it shows |
| --- | --- |
| `sql/01_most_dangerous_walkable_streets.sql` | Streets with the most pedestrian and cyclist crashes per mile |
| `sql/02_crashes_by_hour.sql` | Crashes by hour of day (crashes logged at exactly 00:00 are left out: that means "time unknown") |
| `sql/03_pedestrian_cyclist_injury_crashes.sql` | Every crash that injured or killed a pedestrian or cyclist |
| `scripts/crashes_day_vs_night.py` | Daylight vs after-dark crashes, using each day's real sunset |

Example: the street segments with the most crashes and streetlight complaints:

```sql
WITH crash_counts AS (SELECT segment_id, COUNT(*) AS crashes FROM crashes GROUP BY 1),
     light_counts AS (SELECT segment_id, COUNT(*) AS light_complaints FROM streetlight_complaints GROUP BY 1)
SELECT s.segment_id, s.borough, s.name, s.length_m,
       COALESCE(c.crashes, 0) AS crashes,
       COALESCE(l.light_complaints, 0) AS light_complaints
FROM street_segments s
LEFT JOIN crash_counts c USING (segment_id)
LEFT JOIN light_counts l USING (segment_id)
ORDER BY COALESCE(c.crashes, 0) + COALESCE(l.light_complaints, 0) DESC
LIMIT 10;
```
