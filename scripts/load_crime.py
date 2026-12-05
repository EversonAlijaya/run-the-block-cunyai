"""Download about 2 years of NYPD crime complaints that matter to a runner (violent crimes
against a person, in an outdoor public place) for all five boroughs, load them into Supabase,
and match each one to the street segment it happened on.

Run from the project folder:
    python scripts/load_crime.py

The crime_complaints table is dropped and rebuilt on every run, so running it twice is safe.

Which crimes, and why only these:
- Robbery, assault, sex crimes and murder: crimes against a person, which is what a runner is
  exposed to. Shoplifting, fraud, car theft and the like are left out.
- Only outdoor public places (street, sidewalk, park, bridge, highway, open lot). A crime inside
  an apartment or a store says nothing about how safe the street outside is. Murders often have
  no place type recorded; those are kept (premises is empty), murders indoors are not.
That is about 62,000 complaints instead of about a million, which also keeps the database small.

Things to keep in mind when showing this data (put them in the app and the pitch too):
- These are complaints *reported* to the NYPD, not all crime. Areas that are policed more
  heavily produce more reports, so this layer partly measures policing, not only danger.
- Locations are moved to the nearest intersection or mid-block point for privacy.
- We deliberately do not store suspect or victim race, age or sex.
- The current-year file is updated every few months, so the newest weeks are missing.
"""

from datetime import date, timedelta

import pandas as pd
from sqlalchemy import text

from common import (add_map_index, build_map_points, add_segment_columns, allow_public_read, check_ours, drop_if_ours,
                    get_engine, mark_ours, match_to_segments, socrata_download)

SCRIPT = "load_crime.py"
TABLE = "crime_complaints"
YEARS = 2

# NYPD Complaint Data: "Historic" has every year up to last December, "Current (Year To Date)"
# has this year so far. Two years back needs both.
API_URLS = {
    "historic": "https://data.cityofnewyork.us/resource/qgea-i56i.json",
    "this year": "https://data.cityofnewyork.us/resource/5uac-w243.json",
}

MURDER = "MURDER & NON-NEGL. MANSLAUGHTER"
OFFENSES = ["ROBBERY", "FELONY ASSAULT", "ASSAULT 3 & RELATED OFFENSES", "SEX CRIMES", "RAPE",
            MURDER]
OUTDOOR_PLACES = ["STREET", "PUBLIC SIDEWALK", "PARK/PLAYGROUND", "BRIDGE", "HIGHWAY/PARKWAY",
                  "OPEN AREAS (OPEN LOTS)"]

COLUMNS = [
    "cmplnt_num", "cmplnt_fr_dt", "cmplnt_fr_tm", "ofns_desc", "pd_desc", "law_cat_cd",
    "crm_atpt_cptd_cd", "prem_typ_desc", "loc_of_occur_desc", "parks_nm", "boro_nm",
    "latitude", "longitude",
]
TEXT_COLUMNS = ["ofns_desc", "pd_desc", "law_cat_cd", "crm_atpt_cptd_cd", "prem_typ_desc",
                "loc_of_occur_desc", "parks_nm", "boro_nm"]


def quoted(values: list[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


# ---------- 1. Download only what we need ----------
def download() -> pd.DataFrame:
    since = (date.today() - timedelta(days=365 * YEARS)).isoformat()
    where = (
        f"cmplnt_fr_dt >= '{since}T00:00:00' "
        f"AND ofns_desc IN ({quoted(OFFENSES)}) "
        f"AND (prem_typ_desc IN ({quoted(OUTDOOR_PLACES)}) "
        # Murders often have no place type (written "(null)"); keep those rather than lose them.
        f"     OR (ofns_desc = '{MURDER}' AND (prem_typ_desc IS NULL OR prem_typ_desc = '(null)'))) "
        "AND latitude IS NOT NULL AND longitude IS NOT NULL "
        "AND latitude != 0 AND longitude != 0"
    )
    frames = []
    for name, url in API_URLS.items():
        print(f"Downloading NYPD complaints since {since} ({name})...")
        frames.append(socrata_download(url, COLUMNS, where, id_column="cmplnt_num"))
    # A complaint can be in both files; keep the newer copy ("this year" comes last).
    return pd.concat(frames, ignore_index=True).drop_duplicates("cmplnt_num", keep="last")


# ---------- 2. Clean ----------
def clean(raw: pd.DataFrame) -> pd.DataFrame:
    df = raw.reindex(columns=COLUMNS)
    df["cmplnt_fr_dt"] = pd.to_datetime(df["cmplnt_fr_dt"], errors="coerce").dt.date
    df["cmplnt_fr_tm"] = pd.to_datetime(df["cmplnt_fr_tm"], format="%H:%M:%S",
                                        errors="coerce").dt.time
    df["latitude"] = pd.to_numeric(df["latitude"], errors="coerce")
    df["longitude"] = pd.to_numeric(df["longitude"], errors="coerce")
    for col in TEXT_COLUMNS:  # NYPD writes a missing value as the text "(null)"
        df[col] = (df[col].str.strip().str.replace(r"\s+", " ", regex=True)
                   .replace({"": None, "(null)": None}))
    df = df.dropna(subset=["cmplnt_fr_dt", "latitude", "longitude"])
    return df.drop_duplicates(subset="cmplnt_num")


# ---------- 3. Load into Supabase ----------
def load(df: pd.DataFrame, engine) -> None:
    with engine.begin() as conn:  # one transaction: all of it saves, or none does
        check_ours(conn, TABLE, SCRIPT)  # never replace a teammate's table by accident
        df.to_sql("crime_staging", conn, if_exists="replace", index=False,
                  method="multi", chunksize=1000)
        drop_if_ours(conn, TABLE, SCRIPT)
        conn.execute(text(f"""
            CREATE TABLE {TABLE} (
                complaint_id       TEXT PRIMARY KEY,  -- NYPD's cmplnt_num
                complaint_date     DATE NOT NULL,     -- when it happened (start), not reported
                complaint_time     TIME,              -- 00:00 / 12:00 are often "time unknown"
                offense            TEXT,              -- e.g. ROBBERY, FELONY ASSAULT
                offense_detail     TEXT,              -- e.g. "ROBBERY,OPEN AREA UNCLASSIFIED"
                law_category       TEXT,              -- FELONY / MISDEMEANOR / VIOLATION
                attempted          BOOLEAN,           -- true = attempted, not completed
                premises           TEXT,              -- STREET, PARK/PLAYGROUND, ...
                location_of_occurrence TEXT,          -- FRONT OF, OPPOSITE OF, INSIDE, ...
                park_name          TEXT,
                borough            TEXT,
                latitude           DOUBLE PRECISION,
                longitude          DOUBLE PRECISION,
                location           geometry(Point, 4326) NOT NULL
            )
        """))
        mark_ours(conn, TABLE, SCRIPT)
        allow_public_read(conn, TABLE)  # public data, the map can show it as a layer
        conn.execute(text(f"""
            INSERT INTO {TABLE}
            SELECT cmplnt_num, cmplnt_fr_dt, cmplnt_fr_tm, ofns_desc, pd_desc, law_cat_cd,
                   crm_atpt_cptd_cd = 'ATTEMPTED', prem_typ_desc, loc_of_occur_desc, parks_nm,
                   INITCAP(boro_nm), latitude, longitude,
                   ST_SetSRID(ST_MakePoint(longitude, latitude), 4326)
            FROM crime_staging
        """))
        conn.execute(text("DROP TABLE crime_staging"))
        conn.execute(text(f"CREATE INDEX {TABLE}_location_idx ON {TABLE} USING GIST (location)"))
        add_map_index(conn, TABLE, "complaint_id")  # the map's pages (frontend/app.js)
        build_map_points(conn, "crime")  # the whole layer in one request for the map
        add_segment_columns(conn, TABLE)
        conn.execute(text(f"ANALYZE {TABLE}"))

        print("Matching complaints to street segments...")
        match_to_segments(conn, TABLE, key="complaint_id")

        size = conn.execute(text(
            "SELECT pg_size_pretty(pg_database_size(current_database()))")).scalar()
    print(f"\nLoaded {len(df):,} complaints into {TABLE}. Database size is now {size}.")


if __name__ == "__main__":
    raw = download()
    crimes = clean(raw)
    print(f"{len(raw):,} rows downloaded, {len(crimes):,} kept after cleaning.")
    print(crimes["ofns_desc"].value_counts().to_string())
    load(crimes, get_engine())
