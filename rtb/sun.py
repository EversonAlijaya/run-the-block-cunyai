"""Is it dark in New York at a given time? Needed for night mode.

Uses the standard NOAA solar-position formulas, so it needs no internet and no extra package.
"It is dark" means the sun is more than 6 degrees below the horizon (after civil dusk), which is
about when streetlights start to matter for a runner.
"""

import math
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

NYC_TZ = ZoneInfo("America/New_York")
NYC_LAT, NYC_LON = 40.7180, -74.0119  # BMCC; good enough for all of Manhattan
DARK_BELOW_DEG = -6.0


def sun_elevation(when: datetime, lat: float = NYC_LAT, lon: float = NYC_LON) -> float:
    """Degrees of the sun above the horizon (negative = below)."""
    if when.tzinfo is None:
        when = when.replace(tzinfo=NYC_TZ)
    utc = when.astimezone(timezone.utc)
    day_of_year = utc.timetuple().tm_yday
    hour = utc.hour + utc.minute / 60 + utc.second / 3600

    gamma = 2 * math.pi / 365 * (day_of_year - 1 + (hour - 12) / 24)  # fractional year
    eq_time = 229.18 * (0.000075 + 0.001868 * math.cos(gamma) - 0.032077 * math.sin(gamma)
                        - 0.014615 * math.cos(2 * gamma) - 0.040849 * math.sin(2 * gamma))
    decl = (0.006918 - 0.399912 * math.cos(gamma) + 0.070257 * math.sin(gamma)
            - 0.006758 * math.cos(2 * gamma) + 0.000907 * math.sin(2 * gamma)
            - 0.002697 * math.cos(3 * gamma) + 0.00148 * math.sin(3 * gamma))

    true_solar_minutes = hour * 60 + eq_time + 4 * lon
    hour_angle = math.radians(true_solar_minutes / 4 - 180)
    lat_r = math.radians(lat)
    cos_zenith = (math.sin(lat_r) * math.sin(decl)
                  + math.cos(lat_r) * math.cos(decl) * math.cos(hour_angle))
    return 90 - math.degrees(math.acos(max(-1.0, min(1.0, cos_zenith))))


def is_dark(when: datetime) -> bool:
    return sun_elevation(when) < DARK_BELOW_DEG
