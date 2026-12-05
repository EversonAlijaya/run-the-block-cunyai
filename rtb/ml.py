"""Step 20: predict which street blocks will have a pedestrian or cyclist injury crash next quarter.

Plain-words version (for the slides and the design doc):

- One row per street block per quarter (3 months). The question for each row: "did this block
  have at least one crash that hurt a pedestrian or cyclist in this quarter?" (yes / no).
- The model only sees information from BEFORE that quarter: crashes in the previous 4 quarters,
  injury crashes in the last quarter, streetlight complaints, block length, road type and
  borough. Nothing from the quarter it is predicting, so it cannot cheat (no "leakage").
- Older quarters train the model, the 2 most recent quarters test it. No random split:
  a random split would let the model learn from the future.
- Two models (logistic regression, gradient boosting) are compared with a simple rule:
  "this block had an injury crash in the last year". If a model can't beat that rule, we say so.
- "Yes" is rare (a few percent of blocks per quarter), so accuracy alone is misleading: a model
  that always says "no" would be 95%+ accurate and useless. We report precision (of the blocks
  we flag, how many really had an injury crash), recall (of the blocks that had one, how many we
  flagged) and average precision, and give every method the same number of flags.
- Fairness check: the same numbers per borough, to see whether the model misses more in some
  boroughs than others.

Only street blocks are modelled: crashes are matched to streets, never to park paths or
sidewalks, so those would always be "no" and would only flatter the scores.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from rtb.data import CityData

QUARTER_DAYS = 91
TOP_HIGHWAYS = ["primary", "secondary", "tertiary", "residential", "trunk", "service",
                "living_street", "unclassified", "pedestrian"]


def _hurt(crashes: pd.DataFrame) -> pd.Series:
    return (crashes["number_of_pedestrians_injured"].fillna(0)
            + crashes["number_of_cyclist_injured"].fillna(0)
            + crashes["number_of_pedestrians_killed"].fillna(0)
            + crashes["number_of_cyclist_killed"].fillna(0))


def _road_type(highway) -> str:
    first = str(highway).split(";")[0].strip() if isinstance(highway, str) else "other"
    return first if first in TOP_HIGHWAYS else "other"


@dataclass
class Panel:
    rows: pd.DataFrame          # segment_id, quarter, features..., target
    quarters: list[tuple[pd.Timestamp, pd.Timestamp]]  # (start, end) per quarter, oldest first
    feature_cols: list[str] = field(default_factory=list)


def build_panel(city: CityData, lookback: int = 4) -> Panel:
    """Segment x quarter table. Quarters are counted back from the newest crash, so the last
    quarter is complete."""
    seg = city.segments[city.segments["is_street"]].set_index("segment_id")
    crashes = city.crashes[city.crashes["segment_id"].isin(seg.index)].copy()
    lights = city.lights[city.lights["segment_id"].isin(seg.index)].copy()
    crashes["date"] = pd.to_datetime(crashes["crash_date"])
    lights["date"] = pd.to_datetime(lights["created_date"])
    end = crashes["date"].max() + pd.Timedelta(days=1)
    n_q = int((end - crashes["date"].min()).days // QUARTER_DAYS)
    if n_q <= lookback:
        raise ValueError(f"Need more than {lookback} quarters of crashes, have {n_q}.")
    starts = [end - pd.Timedelta(days=QUARTER_DAYS * (n_q - i)) for i in range(n_q)]
    quarters = [(s, s + pd.Timedelta(days=QUARTER_DAYS)) for s in starts]

    def quarter_of(dates: pd.Series) -> pd.Series:
        q = ((dates - starts[0]).dt.days // QUARTER_DAYS).astype("Int64")
        return q.where((q >= 0) & (q < n_q))

    crashes["q"] = quarter_of(crashes["date"])
    lights["q"] = quarter_of(lights["date"])
    crashes["injury"] = (_hurt(crashes) > 0).astype(int)
    crashes = crashes.dropna(subset=["q"])
    lights = lights.dropna(subset=["q"])

    def grid(df: pd.DataFrame, col: str | None) -> pd.DataFrame:
        vals = df.groupby(["segment_id", "q"])[col].sum() if col else df.groupby(["segment_id", "q"]).size()
        return vals.unstack(fill_value=0).reindex(index=seg.index, columns=range(n_q), fill_value=0)

    all_c, inj_c, lit = grid(crashes, None), grid(crashes, "injury"), grid(lights, None)
    road = seg["highway"].map(_road_type)
    parts = []
    for q in range(lookback, n_q + 1):  # q == n_q is the coming quarter: features only
        target = (inj_c[q] > 0).astype(int).to_numpy() if q < n_q else np.full(len(seg), -1)
        prev = list(range(q - lookback, q))
        parts.append(pd.DataFrame({
            "segment_id": seg.index, "quarter": q,
            "injury_crashes_prev_year": inj_c[prev].sum(axis=1).to_numpy(),
            "injury_crashes_last_quarter": inj_c[q - 1].to_numpy(),
            "all_crashes_prev_year": all_c[prev].sum(axis=1).to_numpy(),
            "streetlight_complaints_prev_year": lit[prev].sum(axis=1).to_numpy(),
            "log_length_m": np.log1p(seg["length_m"].to_numpy(dtype=float)),
            "road_type": road.to_numpy(),
            "borough": seg["borough"].fillna("unknown").to_numpy(),
            "target": target,
        }))
    rows = pd.concat(parts, ignore_index=True)
    feats = ["injury_crashes_prev_year", "injury_crashes_last_quarter", "all_crashes_prev_year",
             "streetlight_complaints_prev_year", "log_length_m", "road_type", "borough"]
    return Panel(rows=rows, quarters=quarters, feature_cols=feats)


def _design(df: pd.DataFrame, columns: list[str] | None = None) -> pd.DataFrame:
    X = pd.get_dummies(df[["injury_crashes_prev_year", "injury_crashes_last_quarter",
                           "all_crashes_prev_year", "streetlight_complaints_prev_year",
                           "log_length_m", "road_type", "borough"]],
                       columns=["road_type", "borough"], dtype=float)
    return X.reindex(columns=columns, fill_value=0.0) if columns is not None else X


def _flag_top(scores: np.ndarray, n_flags: int) -> np.ndarray:
    flags = np.zeros(len(scores), dtype=bool)
    if n_flags > 0:
        flags[np.argsort(-scores, kind="stable")[:n_flags]] = True
    return flags


def _scores(y: np.ndarray, flags: np.ndarray, prob: np.ndarray | None) -> dict:
    from sklearn.metrics import average_precision_score, roc_auc_score
    tp = int((flags & (y == 1)).sum())
    out = {"flagged": int(flags.sum()), "precision": tp / max(flags.sum(), 1),
           "recall": tp / max((y == 1).sum(), 1),
           "false_alarm_rate": int((flags & (y == 0)).sum()) / max((y == 0).sum(), 1)}
    if prob is not None and 0 < y.sum() < len(y):
        out["average_precision"] = float(average_precision_score(y, prob))
        out["roc_auc"] = float(roc_auc_score(y, prob))
    return out


def train_and_evaluate(panel: Panel, test_quarters: int = 2) -> dict:
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    rows = panel.rows[panel.rows["target"] >= 0]
    last = rows["quarter"].max()
    test_mask = rows["quarter"] > last - test_quarters
    train, test = rows[~test_mask], rows[test_mask]
    if train.empty or test.empty:
        raise ValueError("Not enough quarters to train and test; load more history or lower lookback.")
    X_train = _design(train)
    X_test = _design(test, list(X_train.columns))
    y_train, y_test = train["target"].to_numpy(), test["target"].to_numpy()

    models = {
        "logistic regression": make_pipeline(StandardScaler(), LogisticRegression(max_iter=2000)),
        "gradient boosting": HistGradientBoostingClassifier(max_iter=200, learning_rate=0.05,
                                                            random_state=0),
    }
    baseline_flags = test["injury_crashes_prev_year"].to_numpy() > 0
    budget = int(baseline_flags.sum())  # every method gets the same number of flags
    results = {"rule: injury crash in the last year": _scores(y_test, baseline_flags,
                                                               test["injury_crashes_prev_year"].to_numpy(float))}
    probs = {}
    for name, model in models.items():
        model.fit(X_train, y_train)
        p = model.predict_proba(X_test)[:, 1]
        probs[name] = p
        results[name] = _scores(y_test, _flag_top(p, budget), p)

    best = max(models, key=lambda n: results[n].get("average_precision", 0))
    by_borough = {}
    best_flags = _flag_top(probs[best], budget)
    for b, idx in test.groupby("borough").indices.items():
        by_borough[b] = {"blocks": len(idx), "yes_rate": float(y_test[idx].mean()),
                         **_scores(y_test[idx], best_flags[idx], None),
                         # the simple rule's recall here: tells a data gap (both low) from a
                         # model gap (only the model low)
                         "rule_recall": _scores(y_test[idx], baseline_flags[idx], None)["recall"]}
    q0, q1 = panel.quarters[int(test["quarter"].min())][0], panel.quarters[int(last)][1]
    return {"train_rows": len(train), "test_rows": len(test),
            "test_period": f"{q0.date()} to {(q1 - pd.Timedelta(days=1)).date()}",
            "yes_rate_test": float(y_test.mean()), "flag_budget": budget,
            "results": results, "best_model": best, "by_borough": by_borough,
            "models": models, "columns": list(X_train.columns)}


def predict_next_quarter(panel: Panel, report: dict) -> pd.Series:
    """Refit the best model on every quarter, then score each block for the coming quarter
    (features from the latest quarters). Returns probability per segment_id."""
    from sklearn.base import clone

    known = panel.rows[panel.rows["target"] >= 0]
    upcoming = panel.rows[panel.rows["target"] < 0]
    model = clone(report["models"][report["best_model"]])
    model.fit(_design(known, report["columns"]), known["target"].to_numpy())
    return pd.Series(model.predict_proba(_design(upcoming, report["columns"]))[:, 1],
                     index=upcoming["segment_id"].to_numpy(), name="p_injury_crash_next_quarter")


def report_markdown(report: dict) -> str:
    r = report["results"]
    best = report["best_model"]
    base = r["rule: injury crash in the last year"]
    lines = [
        "# Crash risk model: results",
        "",
        f"Test period: {report['test_period']} (the model never saw it). "
        f"{report['train_rows']:,} block-quarters to train, {report['test_rows']:,} to test.",
        f"In the test period {report['yes_rate_test']:.1%} of block-quarters had a crash that hurt a "
        "pedestrian or cyclist, so \"yes\" is rare and accuracy alone would be misleading.",
        f"Every method flags the same number of block-quarters ({report['flag_budget']:,}), "
        "the number the simple rule flags, so the scores compare fairly.",
        "",
        "| Method | Precision | Recall | False alarm rate | Average precision |",
        "|---|---|---|---|---|",
    ]
    for name, s in r.items():
        ap = f"{s['average_precision']:.3f}" if "average_precision" in s else "n/a"
        lines.append(f"| {name} | {s['precision']:.1%} | {s['recall']:.1%} | "
                     f"{s['false_alarm_rate']:.1%} | {ap} |")
    gain = r[best]["recall"] - base["recall"]
    lines += [
        "",
        f"Best model: **{best}**. With the same number of flags it catches "
        f"{r[best]['recall']:.1%} of the blocks that went on to have an injury crash, against "
        f"{base['recall']:.1%} for the simple rule ({gain:+.1%}).",
        "If that gain is small, say so in the pitch: history alone only goes so far. Data that "
        "would help: pedestrian and cyclist counts (foot traffic), speed limits, street design.",
        "",
        "## Fairness check: errors by borough",
        "",
        "| Borough | Blocks tested | Yes rate | Recall | Simple rule's recall | Precision | False alarm rate |",
        "|---|---|---|---|---|---|---|",
    ]
    for b, s in sorted(report["by_borough"].items()):
        rule = f"{s['rule_recall']:.1%}" if "rule_recall" in s else "n/a"
        lines.append(f"| {b} | {s['blocks']:,} | {s['yes_rate']:.1%} | {s['recall']:.1%} | {rule} | "
                     f"{s['precision']:.1%} | {s['false_alarm_rate']:.1%} |")
    lines += [
        "",
        "If recall is much lower in one borough, the model misses more danger there, often "
        "because fewer crashes get reported or matched. Say that out loud; it is exactly what the "
        "Ethics & Equity criterion asks about. If the simple rule is just as low there, the gap "
        "comes from the data (fewer crashes per block, so less history to learn from), not from "
        "the model."
        + (" With only one borough loaded there is nothing to compare yet."
           if len(report["by_borough"]) < 2 else ""),
    ]
    return "\n".join(lines)
