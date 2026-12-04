"""Plan a route from the terminal (and preview it on a map).

    python scripts/plan_route.py "5k loop from Washington Square Park tonight, avoid busy roads"
    python scripts/plan_route.py --pitch               # same 5 km start at 7 AM and 9 PM
    python scripts/plan_route.py --pitch --start "Prospect Park"   # pitch from another place
    python scripts/plan_route.py --synthetic "2 km at 7am"         # fake grid, no database

Writes route_map.html if folium is installed (pip install folium).
"""

import argparse
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rtb.data import synthetic_city  # noqa: E402
from rtb.planner import plan, prepare  # noqa: E402
from rtb.sun import NYC_TZ  # noqa: E402


def show(result: dict) -> None:
    req, route, plain = result["request"], result["route"], result["plain_route"]
    print(f"\n=== {req['text'] or '(no text)'}")
    print(f"start {req['start_name']} | {req['km']} km | {req['when'][:16]} | mode={req['mode']} | "
          f"avoid busy={req['avoid_busy']} | prefer parks={req['prefer_parks']} | parsed by {req['parsed_by']}")
    print(f"our loop:    {route['km']} km, average risk {route['mean_risk']}  -> {', '.join(route['streets'][:8])}")
    print(f"direct loop: {plain['km']} km, average risk {plain['mean_risk']}  -> {', '.join(plain['streets'][:8])}")
    f = result["facts"]
    print(f"facts: {f['minutes_at_6_min_per_km']} min | hotspots avoided {f['crash_hotspots_avoided']} | "
          f"park/greenway {f['park_and_greenway_km']} km | tracks {f['running_tracks_passed'] or 'none'}")
    print(f"explanation ({result['explained_by']}): {result['explanation']}")
    for w in result["warnings"]:
        print(f"warning: {w}")


def save_map(results: list[dict], path: str = "route_map.html") -> None:
    try:
        import folium
    except ImportError:
        print("\n(pip install folium to also get a map preview)")
        return
    start = results[0]["request"]["start"]
    m = folium.Map(location=start, zoom_start=15, tiles="OpenStreetMap")
    colors = ["#2b8a3e", "#1c7ed6", "#e8590c"]
    for i, r in enumerate(results):
        label = r["request"]["when"][11:16] + (" (dark)" if r["request"]["dark"] else "")
        folium.PolyLine(r["plain_route"]["coords"], color="#adb5bd", weight=3, dash_array="6",
                        tooltip=f"direct loop {label}").add_to(m)
        folium.PolyLine(r["route"]["coords"], color=colors[i % 3], weight=5,
                        tooltip=f"our loop {label}: {r['explanation']}").add_to(m)
    folium.Marker(start, tooltip="start").add_to(m)
    m.save(path)
    print(f"\nmap saved to {path}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("text", nargs="?", default="")
    ap.add_argument("--pitch", action="store_true", help="7 AM vs 9 PM, same start")
    ap.add_argument("--start", default="BMCC", help="start place for --pitch")
    ap.add_argument("--km", type=float, default=5.0, help="distance for --pitch")
    ap.add_argument("--synthetic", action="store_true", help="use the fake grid")
    ap.add_argument("--no-llm", action="store_true", help="rules only, no API calls")
    args = ap.parse_args()

    if args.synthetic:
        prepare(synthetic_city())  # otherwise each request loads its own area from Supabase
    use_llm = not args.no_llm
    if args.pitch:
        today = datetime.now(NYC_TZ)
        results = [plan(f"{args.km:g} km loop from {args.start} at {t}", use_llm=use_llm,
                        km=args.km, when=today.replace(hour=h, minute=0))
                   for t, h in (("7am", 7), ("9pm", 21))]
    else:
        results = [plan(args.text, use_llm=use_llm)]
    for r in results:
        show(r)
    save_map(results)
