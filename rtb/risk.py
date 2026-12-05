"""The risk model: how dangerous is each block, at each hour, in daylight or in the dark?

How it works (this is what to say in the pitch and the design doc):

1. Severity weights. A crash that hurt a pedestrian or cyclist counts far more than a
   car-only crash, and a death counts most (see SEVERITY below).
2. Crashes per 100 m. Long blocks get more crashes just by being long, so we divide by length.
3. Empirical Bayes shrinkage. A 20 m block with one crash would otherwise look like the most
   dangerous street in Manhattan. Each block's rate is pulled toward the area average, and the
   pull is stronger for short blocks with little data. This is the standard fix for small
   samples (the same idea insurers use for pricing).
4. Time of day. Each crash is spread over nearby hours (a 1.5 h bell curve), so every block
   gets its own risk curve over the day. Hours with little data fall back to the block's
   all-day rate times the citywide hour pattern.
5. Night mode. After dark, 311 streetlight complaints per 100 m are added, also shrunk.
   Reported violent crime (NYPD complaints of robbery, assault, sex crimes and murder in
   outdoor public places) is added too, per 100 m, shrunk, and by hour like crashes. It counts
   x0.25 in daytime and x0.5 after dark: per hour, violent crime is as common in daylight as in
   the dark, but busier daytime streets mean less risk for each runner. It stays below crashes
   on purpose: the crash data is about pedestrians and cyclists, while crime reports cover
   everyone outdoors and are higher where police patrol more.
6. Sidewalks and paths. Crashes are only matched to streets, so a footpath next to or across
   a street takes that street's risk. Paths away from streets (parks, greenways) have no car
   traffic: low crash risk, but in the dark they count as poorly lit.

The output is an index where 1.0 = an average block at that hour. 3.0 = three times the
average. All numbers here are relative risk from the crash history loaded (2 years), not a guarantee.
"""

from __future__ import annotations

from dataclasses import dataclass

import geopandas as gpd
import numpy as np
import pandas as pd

from rtb.data import CityData

# How much each crash counts.
SEVERITY = {
    "any_crash": 0.2,          # car-only crash: a sign of dangerous traffic
    "person_injured": 1.0,     # each pedestrian or cyclist injured
    "person_killed": 5.0,      # each pedestrian or cyclist killed
}
PER_M = 100.0                  # rates are "per 100 m of street"
MIN_LENGTH_M = 15.0            # very short segments are treated as 15 m long
SIDEWALK_MATCH_M = 15.0        # a path whose middle is this close to a street shares its risk
CARFREE_CRASH_INDEX = 0.3      # paths away from streets: no cars
CARFREE_DARK_LIGHT_INDEX = 1.5 # ...but assume they are less lit than an average street
HOTSPOT_MIN_INJURY_CRASHES = 2 # a "crash hotspot" = a block with at least this many injury crashes
# How much each reported crime counts (NYPD offense names, as stored by scripts/load_crime.py).
CRIME_SEVERITY = {
    "MURDER & NON-NEGL. MANSLAUGHTER": 3.0,
    "RAPE": 2.0,
    "SEX CRIMES": 1.5,
    "ROBBERY": 1.0,
    "FELONY ASSAULT": 1.0,
    "ASSAULT 3 & RELATED OFFENSES": 0.5,
}
CARFREE_CRIME_INDEX = 1.0      # paths away from streets have no crime matched to them: assume average

# Step 16 of the build guide: how much each layer counts in each mode (team's starting guesses).
# risk = crash x crash_index + lighting x light_index + heat x heat_index, plus the park bonus
# on car-free paths. Change them here; scripts/compare_modes.py tests other versions.
MODES = {
    "day":  {"crash": 1.0, "lighting": 0.0, "crime": 0.25, "heat": 0.0, "park_bonus": -0.3},
    # After dark, car-free park paths and greenways get no bonus: they empty out at night, the
    # data has no foot traffic to show it, and NYPD reports barely reach paths away from streets.
    # The runner can still ask for them (Prefer parks): PARK_BONUS_ASKED_AFTER_DARK.
    "dark": {"crash": 1.0, "lighting": 1.0, "crime": 0.5, "heat": 0.0, "park_bonus": 0.0},
    "heat": {"crash": 0.8, "lighting": 0.0, "crime": 0.0, "heat": 1.0, "park_bonus": -0.3},
}
PARK_BONUS_ASKED_AFTER_DARK = -0.1  # Prefer parks after dark: a small nudge, the old default


def park_bonus(mode: str, prefer_parks: bool) -> float:
    """What a car-free path's risk changes by: the mode's bonus, doubled when the runner prefers
    parks; after dark only when they ask."""
    if mode == "dark":
        return PARK_BONUS_ASKED_AFTER_DARK if prefer_parks else 0.0
    return MODES[mode]["park_bonus"] * (2 if prefer_parks else 1)


def crime_weight(mode: str) -> float:
    """How much reported crime counts in this mode (0 = not at all)."""
    return MODES[mode].get("crime", 0.0)
MIN_RISK = 0.05                # a block never costs less than its plain length


def _hours(times: pd.Series) -> np.ndarray:
    """'HH:MM:SS' strings or time objects -> fractional hours. NaN if missing, and also for
    exactly 00:00, which in NYPD data usually means "time unknown" (see the README)."""
    t = pd.to_datetime(times.astype(str), format="%H:%M:%S", errors="coerce")
    hours = (t.dt.hour + t.dt.minute / 60).to_numpy(dtype=float, copy=True)
    hours[hours == 0.0] = np.nan  # spread evenly over the day instead of piling up at midnight
    return hours


def crash_weight(crashes: pd.DataFrame) -> np.ndarray:
    hurt = (crashes["number_of_pedestrians_injured"].fillna(0)
            + crashes["number_of_cyclist_injured"].fillna(0))
    killed = (crashes["number_of_pedestrians_killed"].fillna(0)
              + crashes["number_of_cyclist_killed"].fillna(0))
    return (SEVERITY["any_crash"] + SEVERITY["person_injured"] * hurt
            + SEVERITY["person_killed"] * killed).to_numpy(dtype=float)


def people_hurt(crashes: pd.DataFrame) -> pd.Series:
    return (crashes["number_of_pedestrians_injured"].fillna(0)
            + crashes["number_of_cyclist_injured"].fillna(0)
            + crashes["number_of_pedestrians_killed"].fillna(0)
            + crashes["number_of_cyclist_killed"].fillna(0))


def hour_kernel(hours: np.ndarray, bandwidth: float) -> np.ndarray:
    """(n crashes x 24) weights; each row sums to 1. A missing time is spread evenly."""
    grid = np.arange(24)
    diff = np.abs(hours[:, None] - grid[None, :])
    diff = np.minimum(diff, 24 - diff)  # 23:00 is 1 hour from 00:00
    k = np.exp(-0.5 * (diff / bandwidth) ** 2)
    k = np.where(np.isnan(hours)[:, None], 1.0, k)
    return k / k.sum(axis=1, keepdims=True)


@dataclass
class RiskModel:
    prior_m: float = 100.0         # shrinkage strength: like adding 100 m of average street
    prior_hour_m: float = 300.0    # stronger for single hours, which have less data
    bandwidth_h: float = 1.5
    # Optional: Step 20 model's probability of an injury crash next quarter, per segment_id.
    # When given, each block is pulled toward the model's prediction instead of the area
    # average, so the model and the block's own history are combined.
    segment_prior: pd.Series | None = None

    def fit(self, city: CityData) -> "RiskModel":
        seg = city.segments.set_index("segment_id")
        self.segments = seg
        exposure = np.maximum(seg["length_m"].to_numpy(dtype=float), MIN_LENGTH_M) / PER_M
        self.exposure = pd.Series(exposure, index=seg.index)
        street = seg["is_street"].to_numpy(dtype=bool)

        crashes = city.crashes[city.crashes["segment_id"].isin(seg.index)]
        w = crash_weight(crashes)
        kern = hour_kernel(_hours(crashes["crash_time"]), self.bandwidth_h) * w[:, None]
        by_seg = pd.DataFrame(kern, index=crashes["segment_id"].to_numpy()).groupby(level=0).sum()
        hourly_counts = by_seg.reindex(seg.index).fillna(0.0).to_numpy()   # (n_seg x 24)
        counts = hourly_counts.sum(axis=1)

        # All-day rate per 100 m, shrunk toward the street average.
        mean_rate = counts[street].sum() / exposure[street].sum()
        k = self.prior_m / PER_M
        prior = np.full(len(seg), mean_rate)
        if self.segment_prior is not None and len(self.segment_prior):
            p = self.segment_prior.reindex(seg.index)
            known = p.notna().to_numpy() & street
            if known.any():
                prior[known] = mean_rate * p.to_numpy()[known] / p.to_numpy()[known].mean()
        rate = (counts + k * prior) / (exposure + k)

        # Hour-by-hour: shrink toward (this block's all-day rate) x (citywide share of that hour).
        hour_share = hourly_counts[street].sum(axis=0)
        hour_share = hour_share / hour_share.sum() if hour_share.sum() > 0 else np.full(24, 1 / 24)
        kh = self.prior_hour_m / PER_M
        hourly_rate = (hourly_counts + kh * rate[:, None] * hour_share[None, :]) / (exposure[:, None] + kh)
        crash_index = hourly_rate / (mean_rate * hour_share[None, :])

        # Streetlight complaints per 100 m, shrunk the same way.
        lights = city.lights[city.lights["segment_id"].isin(seg.index)]
        light_counts = lights.groupby("segment_id").size().reindex(seg.index).fillna(0).to_numpy()
        mean_light = max(light_counts[street].sum() / exposure[street].sum(), 1e-9)
        light_index = ((light_counts + k * mean_light) / (exposure + k)) / mean_light

        # Reported violent crime per 100 m, by hour, shrunk like crashes. NYPD writes an unknown
        # time as 00:00 or 12:00, so both are spread evenly over the day.
        crimes = getattr(city, "crimes", None)  # older cached city data has no crimes
        if crimes is None:
            crimes = pd.DataFrame(columns=["segment_id", "complaint_time", "offense"])
        crimes = crimes[crimes["segment_id"].isin(seg.index)]
        self.has_crime = len(crimes) > 0
        if self.has_crime:
            cw = crimes["offense"].map(CRIME_SEVERITY).fillna(1.0).to_numpy(dtype=float)
            ch = _hours(crimes["complaint_time"])
            ch[np.isclose(ch, 12.0)] = np.nan
            ckern = hour_kernel(ch, self.bandwidth_h) * cw[:, None]
            c_hourly = (pd.DataFrame(ckern, index=crimes["segment_id"].to_numpy())
                        .groupby(level=0).sum().reindex(seg.index).fillna(0.0).to_numpy())
            c_counts = c_hourly.sum(axis=1)
            mean_crime = max(c_counts[street].sum() / exposure[street].sum(), 1e-9)
            crime_rate = (c_counts + k * mean_crime) / (exposure + k)
            c_share = c_hourly[street].sum(axis=0)
            c_share = (c_share / c_share.sum() if c_share.sum() > 0 else np.full(24, 1 / 24))
            c_share = np.maximum(c_share, 1e-6)
            crime_index = ((c_hourly + kh * crime_rate[:, None] * c_share[None, :])
                           / (exposure[:, None] + kh)) / (mean_crime * c_share[None, :])
        else:  # no crime data here: the layer is simply left out
            crime_index = np.zeros((len(seg), 24))

        # Paths and sidewalks: share the risk of the street they run along, or count as car-free.
        parent = self._parent_street(city.segments)
        carfree = np.zeros(len(seg), dtype=bool)
        for i, sid in enumerate(seg.index):
            if street[i]:
                continue
            p = parent.get(sid)
            if p is not None:
                j = seg.index.get_loc(p)
                crash_index[i] = crash_index[j]
                light_index[i] = light_index[j]
                crime_index[i] = crime_index[j]
            else:
                crash_index[i] = CARFREE_CRASH_INDEX
                light_index[i] = CARFREE_DARK_LIGHT_INDEX
                crime_index[i] = CARFREE_CRIME_INDEX if self.has_crime else 0.0
                carfree[i] = True

        self.crash_index = pd.DataFrame(crash_index, index=seg.index, columns=range(24))
        self.light_index = pd.Series(light_index, index=seg.index)
        self.crime_index = pd.DataFrame(crime_index, index=seg.index, columns=range(24))
        self.allday_index = pd.Series(rate / mean_rate, index=seg.index)
        self.hour_share = hour_share
        self.parent_street = parent
        self.carfree = pd.Series(carfree, index=seg.index)

        # Plain counts, for explanations ("12 people hurt on this street this year").
        hurt = people_hurt(crashes)
        self.people_hurt = hurt.groupby(crashes["segment_id"]).sum().reindex(seg.index).fillna(0)
        injury_crashes = (hurt > 0).groupby(crashes["segment_id"]).sum().reindex(seg.index).fillna(0)
        self.hotspots = set(injury_crashes[injury_crashes >= HOTSPOT_MIN_INJURY_CRASHES].index)
        self.injury_crashes = injury_crashes  # crashes that hurt a pedestrian or cyclist
        hours = _hours(crashes["crash_time"])
        self._crash_hours = pd.DataFrame({"segment_id": crashes["segment_id"].to_numpy(),
                                          "hour": hours, "hurt": hurt.to_numpy()})
        self.light_complaints = pd.Series(light_counts, index=seg.index)
        self.crime_reports = (crimes.groupby("segment_id").size().reindex(seg.index).fillna(0)
                              if self.has_crime else pd.Series(0.0, index=seg.index))
        dates = pd.to_datetime(crashes["crash_date"], errors="coerce").dropna()
        self.history_months = (max(1, round((dates.max() - dates.min()).days / 30.4))
                               if len(dates) else 0)
        return self

    def _parent_street(self, segments: gpd.GeoDataFrame) -> dict:
        """For each footpath/sidewalk, the street it runs along or crosses (or nothing)."""
        projected = segments.to_crs(32618)  # UTM zone 18N, in metres
        paths = projected[~projected["is_street"]]
        streets = projected[projected["is_street"]]
        if paths.empty or streets.empty:
            return {}
        mids = gpd.GeoDataFrame({"segment_id": paths["segment_id"].to_numpy()},
                                geometry=paths.geometry.interpolate(0.5, normalized=True).to_numpy(),
                                crs=projected.crs)
        joined = gpd.sjoin_nearest(mids, streets[["segment_id", "geometry"]],
                                   max_distance=SIDEWALK_MATCH_M, how="inner",
                                   lsuffix="path", rsuffix="street")
        joined = joined.drop_duplicates("segment_id_path")
        return dict(zip(joined["segment_id_path"], joined["segment_id_street"]))

    def risk(self, hour: float, dark: bool | None = None, mode: str | None = None,
             prefer_parks: bool = False) -> pd.Series:
        """Risk per segment for this hour and mode ("day", "dark", "heat"; default from `dark`).
        Crash part ~1.0 = average block at that hour; lighting adds ~1.0 more after dark, and
        reported crime x0.5 (x0.25 in daytime)."""
        mode = mode or ("dark" if dark else "day")
        w = MODES[mode]
        h = int(round(hour)) % 24
        r = w["crash"] * self.crash_index[h] + w["lighting"] * self.light_index
        if getattr(self, "has_crime", False):
            r = r + crime_weight(mode) * self.crime_index[h]
        # Heat layer (stretch): no heat data loaded yet, so w["heat"] has nothing to multiply.
        r = r + park_bonus(mode, prefer_parks) * self.carfree.astype(float)
        return r.clip(lower=MIN_RISK)

    def hurt_near_hour(self, segment_ids, hour: float, window_h: float = 2.0) -> float:
        """People hurt on these segments in crashes within +-window_h of this hour (whole history)."""
        df = self._crash_hours[self._crash_hours["segment_id"].isin(set(segment_ids))]
        diff = np.abs(df["hour"] - hour)
        diff = np.minimum(diff, 24 - diff)
        return float(df.loc[diff <= window_h, "hurt"].sum())


# ---------- Validation: does the model predict crashes it has not seen? ----------
def holdout_report(city: CityData, split_date: str, top_share: float = 0.10) -> dict:
    """Fit on crashes before split_date, then check how many people hurt after it were on the
    blocks the model ranked riskiest. Compares against two simpler rankings."""
    dates = pd.to_datetime(city.crashes["crash_date"])
    split = pd.Timestamp(split_date)
    train = CityData(city.segments, city.crashes[dates < split], city.lights, city.source)
    test = city.crashes[dates >= split]

    model = RiskModel().fit(train)
    seg = city.segments.set_index("segment_id")
    streets = seg[seg["is_street"]]
    test_hurt = people_hurt(test).groupby(test["segment_id"]).sum().reindex(streets.index).fillna(0)
    total = test_hurt.sum()

    train_c = train.crashes
    raw_counts = pd.Series(crash_weight(train_c), index=train_c["segment_id"]).groupby(level=0).sum()
    raw_counts = raw_counts.reindex(streets.index).fillna(0)
    rankings = {
        "risk model (shrunk rate per 100 m)": model.allday_index.reindex(streets.index),
        "raw crash count (no length, no shrinkage)": raw_counts,
        "raw rate per 100 m (no shrinkage)": raw_counts / np.maximum(streets["length_m"], MIN_LENGTH_M),
    }

    def capture(score: pd.Series) -> float:
        order = score.sort_values(ascending=False).index
        cum_len = streets.loc[order, "length_m"].cumsum()
        top = order[cum_len <= top_share * streets["length_m"].sum()]
        return float(test_hurt.loc[top].sum() / total) if total else float("nan")

    result = {name: capture(s) for name, s in rankings.items()}
    result["random blocks (expected)"] = top_share
    return {"split_date": split_date, "train_crashes": len(train_c), "test_crashes": len(test),
            "test_people_hurt": float(total), "top_share_of_street_length": top_share,
            "share_of_future_people_hurt_captured": result}
