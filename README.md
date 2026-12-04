# run-the-block-cunyai
Safer running routes for CUNY students using NYC open data and AI

## Setup

```bash
pip install -r requirements.txt
```

Create a `.env` file in the project folder with your Supabase connection string
(Supabase → Project Settings → Database → Connection string → URI):

```
DATABASE_URL=postgresql://postgres:<password>@<host>:5432/postgres
```

PostGIS must be enabled (Database → Extensions → `postgis`). Check with `python test_db.py`.

## Data loaders

Every loader can be run twice safely. Each one drops and rebuilds its own tables; `street_segments` is shared with the team and is never dropped.

| Script | Tables | What it loads |
| --- | --- | --- |
| `scripts/load_running_tracks.py` | `running_tracks` | NYC Parks running tracks |
| `scripts/load_crashes.py` | `crashes` | Manhattan crashes, last 12 months |
| `scripts/load_nyc_points.py` | `nyc_crashes`, `nyc_streetlight_complaints` | All NYC crashes and 311 "Street Light Condition" complaints, last 12 months, as points |
| `scripts/load_bmcc_area.py` | `street_segments` (shared), `crashes_near_bmcc`, `streetlight_complaints` | Street segments within 1.5 km of BMCC, plus crashes and 311 streetlight complaints there, each matched to a segment |

### `load_nyc_points.py`

```bash
python scripts/load_nyc_points.py
```

- Plain point tables: each row has `latitude`, `longitude` and a PostGIS `location` point
  (with a spatial index), plus a date index. No street-segment matching.
- Only rows with a location are kept. NYPD leaves `borough` blank for about 1 in 8 crashes.
- Known 311 quirk: complaints filed against a river (e.g. "HUDSON RIVER") are all placed at
  one point in the water, not where the light actually is.
- It only drops a table it created itself (it marks its tables with a comment), so it stops
  instead of replacing a teammate's table that happens to have the same name.

Example: streetlight complaints within 300 m of BMCC (199 Chambers St):

```sql
SELECT descriptor, COUNT(*)
FROM nyc_streetlight_complaints
WHERE ST_DWithin(location::geography,
                 ST_SetSRID(ST_MakePoint(-74.0119, 40.7180), 4326)::geography, 300)
GROUP BY descriptor
ORDER BY 2 DESC;
```

### `load_bmcc_area.py`

```bash
python scripts/load_bmcc_area.py --dry-run   # download + match, print a summary, write nothing
python scripts/load_bmcc_area.py             # same, then load into Supabase
```

- **Street segments** come from OpenStreetMap through OSMnx: one row per block (undirected
  edge, stored with `u < v`). It uses OSMnx's walking filter, but keeps streets tagged
  `sidewalk=separate`, which is most of Manhattan. Otherwise Chambers St, Church St and
  others would be missing. Each segment is labelled with its borough from NYC's official
  outlines; bridges and piers get the nearest borough.
- `street_segments` is the team's shared table (`id`, `borough`, `u`, `v`, `key`, `osmid`,
  `name`, `highway`, `length_m`, `geom`). This script **adds or updates** rows in it on
  `(borough, u, v, key)` and never drops it. Note: that also overwrites the values of a
  teammate's rows for the same edge.
- **Matching:** each crash and complaint is snapped to the nearest street segment
  (`ox.distance.nearest_edges`, in metres). Footpaths, sidewalks and stairs are skipped, so a
  crash lands on the roadway and not on the sidewalk beside it. `segment_id` is
  `street_segments.id`; `segment_distance_m` is how far the point was from it. Points more
  than 100 m from any street are dropped as bad locations (311 puts every "HUDSON RIVER"
  complaint at one spot in the river).
- `crashes_near_bmcc` and `streetlight_complaints` have foreign keys to `street_segments`, so
  while they exist, `street_segments` cannot be dropped or truncated.

Example: the segments with the most crashes and streetlight complaints:

```sql
WITH crash_counts AS (SELECT segment_id, COUNT(*) AS crashes FROM crashes_near_bmcc GROUP BY 1),
     light_counts AS (SELECT segment_id, COUNT(*) AS light_complaints FROM streetlight_complaints GROUP BY 1)
SELECT s.id, s.name, s.length_m,
       COALESCE(c.crashes, 0) AS crashes,
       COALESCE(l.light_complaints, 0) AS light_complaints
FROM street_segments s
LEFT JOIN crash_counts c ON c.segment_id = s.id
LEFT JOIN light_counts l ON l.segment_id = s.id
ORDER BY COALESCE(c.crashes, 0) + COALESCE(l.light_complaints, 0) DESC
LIMIT 10;
```
