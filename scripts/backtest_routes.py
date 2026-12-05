"""Do our routes pass fewer crashes in the FUTURE? A backtest (for the "technical rigor" slide).

    python scripts/backtest_routes.py                 # Manhattan + Brooklyn, 100 starts each
    python scripts/backtest_routes.py --starts 30     # quicker
    python scripts/backtest_routes.py --no-ml         # skip the version with the ML model

The idea: pretend it is a year ago. Plan routes using only the data from before the cutoff
(year 1), then grade them with the injury crashes that happened after it (year 2), which the
planner never saw. scripts/validate_risk.py asks the same question about single blocks; this
asks it about whole routes, which is what runners actually get.

For each random start (a street block picked at random, not by hand) and each time (8 AM
daytime, 9 PM after dark), two 5 km loops are planned exactly as the app plans them
(rtb.router.plan_loop with the risk from rtb.risk.RiskModel):
  - our loop (the app's "safer" loop), and
  - the plain shortest loop of the same length (safety 0), the app's comparison loop.
Each loop is graded by the year-2 crashes that hurt a pedestrian or cyclist on its streets,
per km (the safer loop is sometimes longer), each street counted once and a sidewalk counted
as its street, as the app counts them.

Twice: with the risk model as the app runs it, and with the ML model's predictions as each
block's starting guess (rtb/ml.py; the link the app has but doesn't use yet). The ML model is
also trained on year 1 only, so neither version sees year 2.

Writes reports/backtest_report.md. Only reads the database.
"""

import argparse
import os
import sys
import time
from datetime import datetime

import numpy as np
import pandas as pd
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rtb import ml  # noqa: E402
from rtb.data import CityData, load_from_db  # noqa: E402
from rtb.risk import RiskModel  # noqa: E402
from rtb.router import StreetGraph, plan_loop  # noqa: E402
from rtb.sun import NYC_TZ  # noqa: E402

REPORT = "reports/backtest_report.md"
TIMES = {"8 AM (daytime)": (8, "day"), "9 PM (after dark)": (21, "dark")}
LOOP_KM = 5.0
SEED = 42
BOOTSTRAP = 2000


def injury(crashes: pd.DataFrame) -> pd.Series:
    cols = ["number_of_pedestrians_injured", "number_of_pedestrians_killed",
            "number_of_cyclist_injured", "number_of_cyclist_killed"]
    return crashes[cols].fillna(0).sum(axis=1) > 0


def split_city(city: CityData, cutoff: pd.Timestamp) -> tuple[CityData, pd.DataFrame]:
    """Year-1 data for planning, and the year-2 injury crashes for grading."""
    def before(df: pd.DataFrame, col: str) -> pd.DataFrame:
        return df[pd.to_datetime(df[col]) < cutoff].copy()

    year1 = CityData(segments=city.segments, crashes=before(city.crashes, "crash_date"),
                     lights=before(city.lights, "created_date"), tracks=city.tracks,
                     crimes=before(city.crimes, "complaint_date") if len(city.crimes) else city.crimes,
                     source=f"{city.source}, before {cutoff.date()}")
    later = city.crashes[pd.to_datetime(city.crashes["crash_date"]) >= cutoff]
    return year1, later[injury(later)]


def ml_scores(year1: CityData) -> tuple[pd.Series | None, str]:
    """The ML model trained on year 1 only. Year 1 holds 3 whole quarters (rtb/ml.py counts
    91-day quarters back from the newest crash), so it looks back 1 quarter (the app's version
    looks back 4), trains on one quarter, tests on the next, then predicts year 2's first."""
    try:
        panel = ml.build_panel(year1, lookback=1)
        report = ml.train_and_evaluate(panel, test_quarters=1)
        best = report["results"][report["best_model"]]
        return ml.predict_next_quarter(panel, report), (
            f"{report['best_model']}, recall {best['recall']:.0%} on year 1's last quarter")
    except Exception as error:  # too little data in a borough: say so, don't stop the backtest
        return None, f"not trained ({type(error).__name__}: {error})"


def random_starts(city: CityData, n: int, rng: np.random.Generator) -> list[tuple[float, float]]:
    streets = city.segments[city.segments["is_street"]]
    picks = streets.sample(n=min(n, len(streets)), random_state=int(rng.integers(1 << 31)))
    pts = picks.geometry.representative_point()
    return list(zip(pts.y, pts.x))


def grade(route, later_by_street: pd.Series, parent: dict) -> tuple[int, float]:
    streets = {parent.get(sid, sid) for sid in route.segment_ids}
    return int(later_by_street.reindex(list(streets)).fillna(0).sum()), route.length_m / 1000


def run_borough(name: str, cutoff: pd.Timestamp, n_starts: int, use_ml: bool, rng) -> pd.DataFrame:
    t0 = time.monotonic()
    city = load_from_db(boroughs=[name])
    year1, later = split_city(city, cutoff)
    graph = StreetGraph(year1)
    print(f"{name}: {len(city.segments):,} street segments, {len(year1.crashes):,} year-1 crashes, "
          f"{len(later):,} year-2 injury crashes (loaded in {time.monotonic() - t0:.0f} s)")

    variants = {"risk model (as the app runs)": RiskModel().fit(year1)}
    notes = {}
    if use_ml:
        scores, note = ml_scores(year1)
        notes["ml"] = note
        print(f"  ML model: {note}")
        if scores is not None:
            variants["risk model + ML starting guess"] = RiskModel(segment_prior=scores).fit(year1)
    parent = next(iter(variants.values())).parent_street
    later_by_street = later.assign(street=later["segment_id"].map(lambda s: parent.get(s, s))) \
                           .groupby("street").size()

    safety = 1.0  # the app's default (RouteRequest.safety; 2.0 only with "avoid busy roads")
    rows = []
    starts = random_starts(year1, n_starts, rng)
    for i, (lat, lon) in enumerate(starts):
        if graph.distance_to_network_m(lat, lon) > 300:
            continue
        for when, (hour, mode) in TIMES.items():
            row = {"borough": name, "start": i, "lat": lat, "lon": lon, "time": when}
            try:
                for label, model in variants.items():
                    risk = model.risk(hour, mode=mode)
                    ours, _ = plan_loop(graph, lat, lon, LOOP_KM * 1000, risk, safety=safety)
                    if "plain_crashes" not in row:  # the shortest loop doesn't depend on risk
                        plain, _ = plan_loop(graph, lat, lon, LOOP_KM * 1000, risk, safety=0.0)
                        row["plain_crashes"], row["plain_km"] = grade(plain, later_by_street, parent)
                    row[f"{label}|crashes"], row[f"{label}|km"] = grade(ours, later_by_street, parent)
            except Exception as error:  # no loop from this start (edge of the map, water)
                print(f"  skipped start {i} at {when}: {type(error).__name__}")
                continue
            rows.append(row)
        if (i + 1) % 25 == 0:
            print(f"  {i + 1}/{len(starts)} starts planned ({time.monotonic() - t0:.0f} s)")
    df = pd.DataFrame(rows)
    df.attrs["ml_note"] = notes.get("ml", "not run")
    return df


def summarize(df: pd.DataFrame, label: str, rng) -> dict:
    """Crashes per km on our loops vs the shortest loops, with a 95% bootstrap range."""
    ours = df[f"{label}|crashes"].to_numpy(float)
    ours_km = df[f"{label}|km"].to_numpy(float)
    plain = df["plain_crashes"].to_numpy(float)
    plain_km = df["plain_km"].to_numpy(float)

    def reduction(idx) -> float:
        a = ours[idx].sum() / ours_km[idx].sum()
        b = plain[idx].sum() / plain_km[idx].sum()
        return 1 - a / b if b > 0 else float("nan")

    n = len(df)
    boots = [reduction(rng.integers(0, n, n)) for _ in range(BOOTSTRAP)]
    lo, hi = np.nanpercentile(boots, [2.5, 97.5])
    ours_rate, plain_rate = ours / ours_km, plain / plain_km
    return {"routes": n, "ours_per_km": ours.sum() / ours_km.sum(),
            "plain_per_km": plain.sum() / plain_km.sum(), "reduction": reduction(np.arange(n)),
            "low": lo, "high": hi, "better": int((ours_rate < plain_rate).sum()),
            "same": int(np.isclose(ours_rate, plain_rate).sum()),
            "worse": int((ours_rate > plain_rate).sum()),
            "extra_m": float(((ours_km - plain_km) * 1000).mean())}


def table(results: dict[str, dict]) -> list[str]:
    lines = ["| Group | Routes | Injury crashes per km: our loop | shortest loop | Fewer on ours | "
             "95% range | Ours better / same / worse | Extra distance |",
             "|---|---|---|---|---|---|---|---|"]
    for group, s in results.items():
        lines.append(f"| {group} | {s['routes']} | {s['ours_per_km']:.2f} | {s['plain_per_km']:.2f} | "
                     f"**{s['reduction']:.0%}** | {s['low']:.0%} to {s['high']:.0%} | "
                     f"{s['better']} / {s['same']} / {s['worse']} | {s['extra_m']:+.0f} m |")
    return lines


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--boroughs", default="Manhattan,Brooklyn")
    ap.add_argument("--starts", type=int, default=100, help="random starts per borough")
    ap.add_argument("--cutoff", help="YYYY-MM-DD; default = 1 year before the newest crash")
    ap.add_argument("--no-ml", action="store_true")
    args = ap.parse_args()
    load_dotenv()
    rng = np.random.default_rng(SEED)

    boroughs = [b.strip() for b in args.boroughs.split(",") if b.strip()]
    newest = None
    if args.cutoff:
        cutoff = pd.Timestamp(args.cutoff)
    else:
        from sqlalchemy import text
        from rtb.data import get_engine
        with get_engine().connect() as conn:
            newest = conn.execute(text("SELECT max(crash_date) FROM crashes")).scalar()
        cutoff = pd.Timestamp(newest) - pd.DateOffset(years=1) + pd.Timedelta(days=1)
    print(f"Planning with data before {cutoff.date()}, grading with injury crashes from then on.")

    frames = [run_borough(b, cutoff, args.starts, not args.no_ml, rng) for b in boroughs]
    df = pd.concat(frames, ignore_index=True)
    labels = [c.split("|")[0] for c in df.columns if c.endswith("|crashes")]
    labels = list(dict.fromkeys(labels))

    groups = {"All": df}
    groups.update({f"{b}": df[df["borough"] == b] for b in boroughs})
    groups.update({t: df[df["time"] == t] for t in TIMES})
    out = {label: {g: summarize(d.dropna(subset=[f"{label}|crashes"]), label, rng)
                   for g, d in groups.items() if d[f"{label}|crashes"].notna().any()}
           for label in labels}

    base = labels[0]
    a = out[base]["All"]
    lines = [
        "# Route backtest: do our routes pass fewer crashes in the future?",
        "",
        f"Routes were planned with data from **before {cutoff.date()}** only, then graded with the "
        f"crashes that hurt a pedestrian or cyclist **from {cutoff.date()} on**"
        + (f" (to {newest})" if newest else "") + ", which the planner never saw. "
        f"{args.starts} random starts per borough ({', '.join(boroughs)}), a {LOOP_KM:.0f} km loop "
        f"at 8 AM and at 9 PM, our loop against the plain shortest loop of the same length. "
        "Counted per km, each street once (a sidewalk counts as its street). The 95% range comes "
        f"from resampling the starts {BOOTSTRAP:,} times.",
        "",
        f"**Headline:** routes planned from past data passed **{a['reduction']:.0%} fewer** "
        f"injury crashes per km in the following year than the shortest loops "
        f"(95% range {a['low']:.0%} to {a['high']:.0%}), "
        f"for {a['extra_m']:+.0f} m on a {LOOP_KM:.0f} km loop on average. Ours did better on "
        f"{a['better']} of {a['routes']} routes, the same on {a['same']}, worse on {a['worse']}.",
        "",
    ]
    for label in labels:
        lines += [f"## {label[0].upper()}{label[1:]}", ""] + table(out[label]) + [""]
    if len(labels) > 1:
        m = out[labels[1]]["All"]
        diff = m["reduction"] - a["reduction"]
        lines += ["## Does the ML model help?", "",
                  f"With the ML model's predictions as each block's starting guess, the reduction "
                  f"is {m['reduction']:.0%} (range {m['low']:.0%} to {m['high']:.0%}) against "
                  f"{a['reduction']:.0%} without it: {diff:+.0%}. "
                  + ("The ranges overlap, so this test can't tell them apart: keeping the simpler "
                     "model in the app is the honest choice."
                     if m["low"] <= a["high"] and a["low"] <= m["high"] else
                     ("Adding it helps beyond the overlap of the ranges." if diff > 0 else
                      "Adding it makes routes worse here.")), ""]
    notes = "; ".join(f"{f.attrs['ml_note']} ({b})" for f, b in zip(frames, boroughs))
    lines += ["## How to read this", "",
              "- A street with many crashes last year tends to have many next year, but less "
              "extreme (regression to the mean). That is why routes are graded on a later "
              "period: grading on the data used to plan them would flatter the result.",
              "- Crashes are police-reported and there is no foot-traffic data, so \"fewer "
              "reported injury crashes per km\" is the claim, not \"safer for you\".",
              "- Same streets, same loop length rules and the same code as the app "
              "(rtb.router.plan_loop, rtb.risk.RiskModel); only the data stops at the cutoff.",
              f"- ML model (trained on year 1 only, 1-quarter lookback, so weaker than the app's 4-quarter version): {notes}.",
              f"- Made by scripts/backtest_routes.py on {datetime.now(NYC_TZ):%Y-%m-%d}. "
              f"Random starts use seed {SEED}, so a rerun picks the same starts.", ""]
    os.makedirs(os.path.dirname(REPORT), exist_ok=True)
    with open(REPORT, "w") as f:
        f.write("\n".join(lines))
    print("\n".join(lines[8:]))
    print(f"\nWrote {REPORT}")


if __name__ == "__main__":
    main()
