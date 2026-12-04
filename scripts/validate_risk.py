"""Does the risk model predict crashes it has never seen? (For the "technical rigor" slide.)

    python scripts/validate_risk.py                  # train on the first 9 months, test on the last 3
    python scripts/validate_risk.py --split 2026-08-01
    python scripts/validate_risk.py --synthetic      # fake grid, no database

Reads: of everyone hurt in the test months, what share were on the 10% of street length the
model ranked riskiest? Random blocks would get about 10%.
"""

import argparse
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rtb.data import load, synthetic_city  # noqa: E402
from rtb.risk import holdout_report  # noqa: E402

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", help="YYYY-MM-DD; default = 3 months before the newest crash")
    ap.add_argument("--top", type=float, default=0.10, help="share of street length to flag")
    ap.add_argument("--synthetic", action="store_true")
    args = ap.parse_args()

    city = synthetic_city() if args.synthetic else load()
    split = args.split or (pd.to_datetime(city.crashes["crash_date"]).max()
                           - pd.DateOffset(months=3)).date().isoformat()
    report = holdout_report(city, split, top_share=args.top)

    print(f"Trained on {report['train_crashes']:,} crashes before {split}; "
          f"tested on {report['test_crashes']:,} crashes after "
          f"({report['test_people_hurt']:.0f} pedestrians/cyclists hurt).")
    print(f"Share of those people hurt on the {args.top:.0%} of street length ranked riskiest:")
    for name, share in report["share_of_future_people_hurt_captured"].items():
        print(f"  {share:6.1%}  {name}")
