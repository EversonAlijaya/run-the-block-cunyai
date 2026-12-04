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

Every loader drops and rebuilds its tables, so running one twice is safe.

| Script | Tables | What it loads |
| --- | --- | --- |
| `scripts/load_running_tracks.py` | `running_tracks` | NYC Parks running tracks |
| `scripts/load_crashes.py` | `crashes` | Manhattan crashes, last 12 months |
| `scripts/load_bmcc_area.py` | `street_segments`, `crashes_near_bmcc`, `streetlight_complaints` | Street network, crashes and 311 streetlight complaints within 1.5 km of BMCC, last 12 months, each crash/complaint matched to a street segment |

### `load_bmcc_area.py`

```bash
python scripts/load_bmcc_area.py --dry-run   # download + match, print a summary, write nothing
python scripts/load_bmcc_area.py             # same, then load into Supabase
```

- **Street segments** come from OpenStreetMap through OSMnx: one row per block (undirected
  edge). It uses OSMnx's walking filter, but keeps streets tagged `sidewalk=separate`, which is
  most of Manhattan. Otherwise Chambers St, Church St and others would be missing.
  `is_street` is false for footpaths, mapped sidewalks and stairs.
- **Matching:** each crash and complaint is snapped to the nearest street segment
  (`ox.distance.nearest_edges`, in metres). Footpaths and sidewalks are skipped, so a crash
  lands on the roadway and not on the sidewalk beside it. `segment_distance_m` records how
  far the point was from that street. Points more than 100 m from any street are dropped as
  bad locations (311 puts every "HUDSON RIVER" complaint at one spot in the river).
- The OSM download is cached in `.cache/osmnx`. If the public Overpass servers are busy, the
  script retries across mirrors.

Example: the segments with the most crashes and streetlight complaints:

```sql
WITH crash_counts AS (SELECT segment_id, COUNT(*) AS crashes FROM crashes_near_bmcc GROUP BY 1),
     light_counts AS (SELECT segment_id, COUNT(*) AS light_complaints FROM streetlight_complaints GROUP BY 1)
SELECT s.segment_id, s.name, s.length_m,
       COALESCE(c.crashes, 0) AS crashes,
       COALESCE(l.light_complaints, 0) AS light_complaints
FROM street_segments s
LEFT JOIN crash_counts c USING (segment_id)
LEFT JOIN light_counts l USING (segment_id)
ORDER BY COALESCE(c.crashes, 0) + COALESCE(l.light_complaints, 0) DESC
LIMIT 10;
```
