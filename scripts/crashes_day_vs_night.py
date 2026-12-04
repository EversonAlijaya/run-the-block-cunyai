"""Compare pedestrian and cyclist crashes in daylight vs after dark, using each day's real sunset.

Run from the project folder:
    python scripts/crashes_day_vs_night.py

Only reads from the database; it does not change anything.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
from astral import LocationInfo
from astral.sun import sun

from common import get_engine

NYC = LocationInfo("New York", "USA", "America/New_York", 40.7128, -74.0060)
TZ = ZoneInfo(NYC.timezone)

QUERY = """
    SELECT crash_date, crash_time,
           number_of_pedestrians_killed + number_of_cyclist_killed AS killed
    FROM crashes
    WHERE number_of_pedestrians_injured + number_of_pedestrians_killed
        + number_of_cyclist_injured + number_of_cyclist_killed > 0
      AND crash_time <> '00:00'   -- 00:00 means "time unknown", so we can't tell day from night
"""


def sun_times(day):
    """Sunrise and sunset in NYC for one date, in New York local time (handles daylight saving)."""
    s = sun(NYC.observer, date=day, tzinfo=TZ)
    return s["sunrise"].time(), s["sunset"].time()


def main():
    crashes = pd.read_sql(QUERY, get_engine())

    # Work out sunrise and sunset once per date (~730 dates), not once per crash.
    times = {day: sun_times(day) for day in crashes["crash_date"].unique()}
    crashes["sunrise"] = crashes["crash_date"].map(lambda d: times[d][0])
    crashes["sunset"] = crashes["crash_date"].map(lambda d: times[d][1])

    is_dark = (crashes["crash_time"] < crashes["sunrise"]) | (crashes["crash_time"] >= crashes["sunset"])
    crashes["light"] = is_dark.map({True: "Dark", False: "Daylight"})

    summary = crashes.groupby("light").agg(crashes=("killed", "size"), killed=("killed", "sum"))
    summary["share_of_crashes"] = (summary["crashes"] / summary["crashes"].sum() * 100).round(1).astype(str) + "%"
    summary["killed_per_1000_crashes"] = (summary["killed"] / summary["crashes"] * 1000).round(1)

    first, last = crashes["crash_date"].min(), crashes["crash_date"].max()
    print(f"Pedestrian and cyclist crashes in NYC, {first} to {last}")
    print("(crashes with an unknown time are left out)\n")
    print(summary.to_string())

    dark, day = summary.loc["Dark"], summary.loc["Daylight"]
    ratio = dark["killed_per_1000_crashes"] / day["killed_per_1000_crashes"]
    print(f"\nA pedestrian or cyclist crash after dark is {ratio:.1f}x as likely to kill someone "
          f"as one in daylight.")

    # Example: how much the meaning of "after dark" moves across the year.
    for example in ["2026-06-21", "2026-12-21"]:
        rise, set_ = sun_times(datetime.fromisoformat(example).date())
        print(f"On {example}, it is dark before {rise:%H:%M} and after {set_:%H:%M}.")


if __name__ == "__main__":
    main()
