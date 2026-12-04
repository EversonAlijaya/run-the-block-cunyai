"""Build guide Step 19: test 2 or 3 versions of the mode weights and see which routes look best.

    python scripts/compare_modes.py                                # 5 km from BMCC
    python scripts/compare_modes.py --start 40.7308,-73.9973 --km 5  # another start
    python scripts/compare_modes.py --synthetic

For each version and mode it prints: how much lower the loop's risk is than the plain shortest
loop, how much longer it is, and crash hotspots avoided. Keep the version whose routes look most
sensible on the map (scripts/plan_route.py draws them), and put the reason in the pitch.
"""

import argparse
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rtb import risk as risk_module  # noqa: E402
from rtb.data import synthetic_city  # noqa: E402
from rtb.planner import _context, prepare  # noqa: E402
from rtb.router import plan_loop  # noqa: E402
from rtb.sun import NYC_TZ  # noqa: E402

VERSIONS = {
    "A: team's first guess": risk_module.MODES,
    "B: lighting counts half": {**risk_module.MODES,
                                "dark": {**risk_module.MODES["dark"], "lighting": 0.5}},
    "C: bigger park bonus": {m: {**w, "park_bonus": w["park_bonus"] * 2}
                             for m, w in risk_module.MODES.items()},
}

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="40.7180,-74.0119", help="lat,lon (default BMCC)")
    ap.add_argument("--km", type=float, default=5.0)
    ap.add_argument("--synthetic", action="store_true")
    args = ap.parse_args()
    lat, lon = (float(x) for x in args.start.split(","))
    if args.synthetic:
        prepare(synthetic_city())
        lat, lon = 40.7160, -74.0120
    target = args.km * 1000
    ctx = _context(lat, lon, target)
    today = datetime.now(NYC_TZ)

    print(f"{args.km} km loops from {lat}, {lon} ({ctx['city'].source})\n")
    print(f"{'version':26} {'mode':5} {'risk vs plain':>14} {'extra length':>13} {'hotspots avoided':>17}")
    for name, weights in VERSIONS.items():
        risk_module.MODES = weights
        for mode, hour in (("day", 8), ("dark", 21)):
            r = ctx["model"].risk(hour, mode=mode)
            safe, _ = plan_loop(ctx["graph"], lat, lon, target, r, safety=1.0)
            plain, _ = plan_loop(ctx["graph"], lat, lon, target, r, safety=0.0)
            lower = 1 - safe.mean_risk / plain.mean_risk if plain.mean_risk else 0
            extra = safe.length_m / plain.length_m - 1
            avoided = len(set(plain.segment_ids) & ctx["model"].hotspots - set(safe.segment_ids))
            print(f"{name:26} {mode:5} {lower:>13.0%} {extra:>+12.0%} {avoided:>17}")
