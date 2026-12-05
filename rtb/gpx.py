"""A planned route as a GPX file, the format Strava, Garmin Connect, Komoot and watch apps
import. Runna has no API, but it can use a route saved in Strava (Runna Labs: Add Route).

GPX 1.1 (topografix.com/GPX/1/1): one track with one segment of points, no times (it's a plan,
not a recorded run). frontend/gpx.js writes the same file in the browser for the map site.
"""

from __future__ import annotations

import re
from xml.sax.saxutils import escape

MAP_LINK = "https://map-production-fa049268.up.railway.app"


def gpx_name(start: str, km: float, hour: int | None = None, end: str | None = None) -> str:
    """'Run the Block: Washington Square Park, 5.2 km, 9 PM' (or 'A to B, 3.1 km')."""
    place = re.split(r",", start or "My start")[0].strip()[:70] or "My start"
    if end:
        place += " to " + (re.split(r",", end)[0].strip()[:70] or "the end")
    when = f", {hour % 12 or 12} {'AM' if hour < 12 else 'PM'}" if hour is not None else ""
    return f"Run the Block: {place}, {km:.1f} km{when}"


def filename(name: str) -> str:
    """A safe file name: letters, digits and dashes, e.g. run-the-block-washington-square-park-5-2-km.gpx."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:80] or "run-the-block"
    return f"{slug}.gpx"


def to_gpx(points: list, *, name: str, description: str = "", link: str = MAP_LINK) -> str:
    """points: [lat, lon] pairs in order. Returns the GPX file's text."""
    if len(points) < 2:
        raise ValueError("A route needs at least two points.")
    pts = "\n".join(f'      <trkpt lat="{float(lat):.6f}" lon="{float(lon):.6f}"/>' for lat, lon in points)
    n, d = escape(name), escape(description)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<gpx version="1.1" creator="Run the Block (CUNY AI Innovation Challenge, BMCC)"\n'
        '     xmlns="http://www.topografix.com/GPX/1/1"\n'
        '     xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"\n'
        '     xsi:schemaLocation="http://www.topografix.com/GPX/1/1 http://www.topografix.com/GPX/1/1/gpx.xsd">\n'
        f'  <metadata>\n    <name>{n}</name>\n    <desc>{d}</desc>\n'
        f'    <link href="{escape(link, {chr(34): "&quot;"})}"><text>Run the Block</text></link>\n  </metadata>\n'
        f'  <trk>\n    <name>{n}</name>\n    <desc>{d}</desc>\n    <type>running</type>\n'
        f'    <trkseg>\n{pts}\n    </trkseg>\n  </trk>\n</gpx>\n'
    )
