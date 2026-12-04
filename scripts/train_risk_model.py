"""Build guide Step 20: train and test the crash prediction model, then save its scores.

    python scripts/train_risk_model.py               # boroughs from RTB_BOROUGHS (default Manhattan)
    python scripts/train_risk_model.py --synthetic   # fake grid, no database

Writes:
    reports/risk_model_report.md   results in plain words, for the slides and the design doc
    .cache/rtb_model_scores.pkl     each block's predicted chance of an injury crash next
                                    quarter; the route planner uses it automatically
"""

import argparse
import os
import pickle
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rtb.data import load, synthetic_city  # noqa: E402
from rtb.ml import build_panel, predict_next_quarter, report_markdown, train_and_evaluate  # noqa: E402

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--synthetic", action="store_true")
    ap.add_argument("--lookback", type=int, default=4, help="quarters of history used as features")
    ap.add_argument("--test-quarters", type=int, default=2)
    args = ap.parse_args()

    print("Loading data...")
    city = synthetic_city() if args.synthetic else load()
    print(f"  {city.source}: {len(city.segments):,} segments, {len(city.crashes):,} crashes")
    panel = build_panel(city, lookback=args.lookback)
    print(f"  {len(panel.quarters)} quarters, {len(panel.rows):,} block-quarter rows")

    print("Training and testing (older quarters train, newest quarters test)...")
    report = train_and_evaluate(panel, test_quarters=args.test_quarters)
    text = report_markdown(report)
    print("\n" + text)

    Path("reports").mkdir(exist_ok=True)
    Path("reports/risk_model_report.md").write_text(text + "\n")
    scores = predict_next_quarter(panel, report)
    if not args.synthetic:  # never let fake-grid scores leak into the real app
        Path(".cache").mkdir(exist_ok=True)
        with open(".cache/rtb_model_scores.pkl", "wb") as f:
            pickle.dump(scores, f)
        print(f"\nSaved scores for {len(scores):,} blocks to .cache/rtb_model_scores.pkl "
              "(the route planner now uses them).")
    print("Saved the report to reports/risk_model_report.md")
