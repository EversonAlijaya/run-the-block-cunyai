# Route backtest: do our routes pass fewer crashes in the future?

Routes were planned with data from **before 2025-12-02** only, then graded with the crashes that hurt a pedestrian or cyclist **from 2025-12-02 on** (to 2026-12-01), which the planner never saw. 100 random starts per borough (Manhattan, Brooklyn), a 5 km loop at 8 AM and at 9 PM, our loop against the plain shortest loop of the same length. Counted per km, each street once (a sidewalk counts as its street). The 95% range comes from resampling the starts 2,000 times.

**Headline:** routes planned from past data passed **66% fewer** injury crashes per km in the following year than the shortest loops (95% range 63% to 70%), for +35 m on a 5 km loop on average. Ours did better on 358 of 400 routes, the same on 4, worse on 38.

## Risk model (as the app runs)

| Group | Routes | Injury crashes per km: our loop | shortest loop | Fewer on ours | 95% range | Ours better / same / worse | Extra distance |
|---|---|---|---|---|---|---|---|
| All | 400 | 0.76 | 2.26 | **66%** | 63% to 70% | 358 / 4 / 38 | +35 m |
| Manhattan | 200 | 1.00 | 3.00 | **67%** | 62% to 71% | 177 / 2 / 21 | +29 m |
| Brooklyn | 200 | 0.52 | 1.52 | **66%** | 61% to 69% | 181 / 2 / 17 | +42 m |
| 8 AM (daytime) | 200 | 0.60 | 2.26 | **73%** | 69% to 77% | 183 / 3 / 14 | +22 m |
| 9 PM (after dark) | 200 | 0.91 | 2.26 | **60%** | 54% to 65% | 175 / 1 / 24 | +48 m |

## Risk model + ML starting guess

| Group | Routes | Injury crashes per km: our loop | shortest loop | Fewer on ours | 95% range | Ours better / same / worse | Extra distance |
|---|---|---|---|---|---|---|---|
| All | 400 | 0.66 | 2.26 | **71%** | 67% to 74% | 360 / 3 / 37 | +23 m |
| Manhattan | 200 | 0.86 | 3.00 | **71%** | 67% to 75% | 179 / 2 / 19 | +14 m |
| Brooklyn | 200 | 0.46 | 1.52 | **70%** | 66% to 73% | 181 / 1 / 18 | +33 m |
| 8 AM (daytime) | 200 | 0.51 | 2.26 | **77%** | 74% to 81% | 185 / 3 / 12 | +19 m |
| 9 PM (after dark) | 200 | 0.81 | 2.26 | **64%** | 59% to 69% | 175 / 0 / 25 | +28 m |

## Does the ML model help?

With the ML model's predictions as each block's starting guess, the reduction is 71% (range 67% to 74%) against 66% without it: +4%. The ranges overlap, so this test can't tell them apart: keeping the simpler model in the app is the honest choice.

## How to read this

- A street with many crashes last year tends to have many next year, but less extreme (regression to the mean). That is why routes are graded on a later period: grading on the data used to plan them would flatter the result.
- Crashes are police-reported and there is no foot-traffic data, so "fewer reported injury crashes per km" is the claim, not "safer for you".
- Same streets, same loop length rules and the same code as the app (rtb.router.plan_loop, rtb.risk.RiskModel); only the data stops at the cutoff.
- ML model (trained on year 1 only, 1-quarter lookback, so weaker than the app's 4-quarter version): gradient boosting, recall 24% on year 1's last quarter (Manhattan); gradient boosting, recall 19% on year 1's last quarter (Brooklyn).
- Made by scripts/backtest_routes.py on 2026-12-05. Random starts use seed 42, so a rerun picks the same starts.
