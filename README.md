# Run the Block

**Running loops in New York City that pass fewer streets with reported crashes.**

🥈 2nd place, AI Data Science Track, CUNY AI Innovation Challenge (December 2026)

[**Try the map**](https://map-production-fa049268.up.railway.app/map.html) · [Website](https://map-production-fa049268.up.railway.app) · [Use it in Claude, ChatGPT or Gemini](docs/mcp.md) · [Test results](reports/backtest_report.md)

![Run the Block planning a 5 km loop from Washington Square Park at 9 PM. The green loop is ours and the dashed line is the shortest loop.](frontend/img/landing-map-desktop.webp)

## The problem

Running and map apps mostly plan for distance. They don't tell you that the short way passes
the corners where people keep getting hit, or that a street changes after dark. In two years of
NYC data, crashes involving pedestrians or cyclists led to 13.8 deaths per 1,000 crashes after
sunset, compared with 6.0 in daylight.

## What it does

Pick a start, a distance and an hour, or type something like "5k from Washington Square
tonight." You get a loop that avoids the blocks with the most reported injury crashes, next to
the plain shortest loop of the same length, so you can see the trade-off yourself.

- **Changes by hour.** Every block has a crash score for each hour of the day. After dark,
  blocks with broken streetlight complaints count extra.
- **Gives you choices.** Up to two other loops on different streets, or a route from one place
  to another.
- **Works in any language.** AI reads the request and explains the route. If the AI is slow, simple
  rules take over.
- **Goes with you.** It works on phones and exports to Strava, Garmin and other running apps.

## Does it work?

We planned 400 loops using only data from before December 2, 2025. Then we counted the
injury crashes that happened on those streets over the **next** year, which the planner never saw.

| | Our loops | Shortest loops |
| --- | --- | --- |
| Injury crashes per km | **0.76** | 2.26 |

That is **66% fewer** (95% range: 63% to 70%), for about 35 extra meters on a 5 km loop. Ours did
better on 358 of the 400 loops, the same on 4 and worse on 38.

We also tried a machine learning model. It scored 71%, but the ranges overlapped, so we
couldn't say it was really better and kept the simpler version. The full results are in the
[backtest report](reports/backtest_report.md) and the [risk model report](reports/risk_model_report.md).

## How it works

1. **Collect.** Load 164,633 NYPD crash records, 70,520 streetlight complaints and violent crime
   reports from NYC Open Data into one database.
2. **Match.** Connect each report to the nearest street, using the OpenStreetMap street network.
3. **Score.** Give each block a risk score by hour. Blocks with very little data are pulled toward the
   average, so one unlucky crash doesn't make a quiet street look dangerous (this is called
   Empirical Bayes).
4. **Route.** Search for a loop of the right length with the lowest total risk, and compare it with the
   shortest one.

**Built with:** Python, FastAPI, Supabase (PostgreSQL and PostGIS), NetworkX, scikit-learn, Leaflet,
Gemini, OpenAI and MCP. Hosted on Railway.

## Limits

- **We never call a route safe.** It only knows about crashes that were reported.
- 311 complaints depend on who reports them, and crime reports partly show where police patrol. That's
  why crime counts much less than crashes (a quarter as much by day, half after dark).
- There is no foot traffic data, so a busy street and a risky street can look alike.
- Routes cover **Manhattan and Brooklyn** for now. Queens, the Bronx and Staten Island are next.

[Privacy page](https://route-api-production-7862de6f.up.railway.app/privacy)

## Team

Built by four BMCC students during a two-day hackathon.

| | Main work |
| --- | --- |
| **Everson Alijaya** | Database and data loading, matching reports to streets, the 400-route backtest, the hour slider, alternative routes, start-to-end routes and start address search |
| **Luigui Sánchez Soca** | Risk scoring, loop routing, AI requests and explanations, the route API and the chatbot connector |
| **Behruz Tolibov** | Map page, phone layout, Follow me and the SOS button |
| **Mamadou Bah** | Project guide and presentation |

## Run it yourself

You can try the planner without a database. This demo uses a made-up street grid:

```bash
git clone https://github.com/EversonAlijaya/run-the-block-cunyai.git
cd run-the-block-cunyai
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
RTB_SYNTHETIC=1 uvicorn rtb.api:app --port 8001
```

Then open <http://localhost:8001/plan?lat=40.718&lon=-74.0119&km=5&time=21:00&mode=dark> to see a
planned loop as data. To run the tests, use `python -m pytest tests`.

For real routes you need your own Supabase database. The steps are below, and the map page has
[its own guide](frontend/README.md).

<details>
<summary><b>Set up the database</b></summary>

Create a `.env` file in the project folder with your Supabase connection string. In Supabase,
click **Connect** and copy the **Session pooler** URI (the "Direct connection" one only works
on IPv6 networks and fails on most home and campus Wi-Fi). Put your database password in
place of `[YOUR-PASSWORD]`, without the brackets:

```
DATABASE_URL=postgresql://postgres.<project-ref>:<password>@aws-<n>-<region>.pooler.supabase.com:5432/postgres
```

PostGIS must be enabled (Database → Extensions → `postgis`). Check with `python test_db.py`.

</details>

<details>
<summary><b>Data, tables and loaders</b></summary>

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

</details>

<details>
<summary><b>SQL and analysis</b></summary>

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

</details>
