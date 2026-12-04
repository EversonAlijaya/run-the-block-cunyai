"""Build guide Step 22: plain-English input.

    from ai.parse import parse_request
    req = parse_request("5k loop from Washington Square Park tonight, avoid busy roads")
    req.lat, req.lon, req.km, req.when, req.avoid_busy, req.prefer_parks
Raises ValueError with a friendly message for a start place outside NYC.
"""

from rtb.ai import parse_request

__all__ = ["parse_request"]
