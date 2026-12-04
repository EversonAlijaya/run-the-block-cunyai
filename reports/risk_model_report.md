# Crash risk model: results

Test period: 2026-06-03 to 2026-12-01 (the model never saw it). 51,960 block-quarters to train, 51,960 to test.
In the test period 3.0% of block-quarters had a crash that hurt a pedestrian or cyclist, so "yes" is rare and accuracy alone would be misleading.
Every method flags the same number of block-quarters (4,167), the number the simple rule flags, so the scores compare fairly.

| Method | Precision | Recall | False alarm rate | Average precision |
|---|---|---|---|---|
| rule: injury crash in the last year | 19.6% | 52.0% | 6.6% | 0.158 |
| logistic regression | 20.8% | 55.2% | 6.5% | 0.233 |
| gradient boosting | 21.9% | 58.0% | 6.5% | 0.246 |

Best model: **gradient boosting**. With the same number of flags it catches 58.0% of the blocks that went on to have an injury crash, against 52.0% for the simple rule (+6.0%).
If that gain is small, say so in the pitch: history alone only goes so far. Data that would help: pedestrian and cyclist counts (foot traffic), speed limits, street design.

## Fairness check: errors by borough

| Borough | Blocks tested | Yes rate | Recall | Precision | False alarm rate |
|---|---|---|---|---|---|
| Manhattan | 51,960 | 3.0% | 58.0% | 21.9% | 6.5% |

If recall is much lower in one borough, the model misses more danger there, often because fewer crashes get reported or matched. Say that out loud; it is exactly what the Ethics & Equity criterion asks about. With only one borough loaded there is nothing to compare yet.
