# Crash risk model: results

Test period: 2026-06-03 to 2026-12-01 (the model never saw it). 198,280 block-quarters to train, 198,280 to test.
In the test period 1.9% of block-quarters had a crash that hurt a pedestrian or cyclist, so "yes" is rare and accuracy alone would be misleading.
Every method flags the same number of block-quarters (10,398), the number the simple rule flags, so the scores compare fairly.

| Method | Precision | Recall | False alarm rate | Average precision |
|---|---|---|---|---|
| rule: injury crash in the last year | 15.6% | 43.6% | 4.5% | 0.114 |
| logistic regression | 17.0% | 47.6% | 4.4% | 0.180 |
| gradient boosting | 17.9% | 50.3% | 4.4% | 0.202 |

Best model: **gradient boosting**. With the same number of flags it catches 50.3% of the blocks that went on to have an injury crash, against 43.6% for the simple rule (+6.7%).
If that gain is small, say so in the pitch: history alone only goes so far. Data that would help: pedestrian and cyclist counts (foot traffic), speed limits, street design.

## Fairness check: errors by borough

| Borough | Blocks tested | Yes rate | Recall | Simple rule's recall | Precision | False alarm rate |
|---|---|---|---|---|---|---|
| Brooklyn | 146,320 | 1.5% | 41.8% | 37.5% | 15.0% | 3.5% |
| Manhattan | 51,960 | 3.0% | 61.9% | 52.0% | 21.9% | 6.9% |

If recall is much lower in one borough, the model misses more danger there, often because fewer crashes get reported or matched. Say that out loud; it is exactly what the Ethics & Equity criterion asks about. If the simple rule is just as low there, the gap comes from the data (fewer crashes per block, so less history to learn from), not from the model.
