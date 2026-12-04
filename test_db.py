"""Checks that we can reach the Supabase database and that PostGIS is turned on."""

import os

from dotenv import load_dotenv
from sqlalchemy import create_engine, text

# Read the variables in the .env file (like DATABASE_URL) into the program.
load_dotenv()
database_url = os.getenv("DATABASE_URL")

if not database_url:
    raise SystemExit("DATABASE_URL is empty. Paste your Supabase connection string into .env first.")

# Supabase gives a "postgresql://..." URL. Tell SQLAlchemy to use the psycopg2 driver.
if database_url.startswith("postgres://"):
    database_url = database_url.replace("postgres://", "postgresql+psycopg2://", 1)
elif database_url.startswith("postgresql://"):
    database_url = database_url.replace("postgresql://", "postgresql+psycopg2://", 1)

# The engine manages the connection to the database.
engine = create_engine(database_url)

with engine.connect() as conn:
    print("Connected to the database!")
    try:
        version = conn.execute(text("SELECT PostGIS_Version();")).scalar()
        print("PostGIS version:", version)
    except Exception:
        print("Connected, but PostGIS is not turned on.")
        print("In Supabase, go to Database -> Extensions, search 'postgis', and enable it.")
