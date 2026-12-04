-- NYC crashes in the last 2 years, by hour of the day.
-- Crashes logged at exactly 00:00 are left out: that is how unknown times are
-- recorded, and keeping them would make midnight look twice as dangerous as it is.
SELECT
    EXTRACT(HOUR FROM crash_time)::int AS hour,
    COUNT(*) AS all_crashes,
    COUNT(*) FILTER (
        WHERE number_of_pedestrians_injured + number_of_pedestrians_killed
            + number_of_cyclist_injured + number_of_cyclist_killed > 0
    ) AS pedestrian_cyclist_crashes,
    SUM(number_of_pedestrians_killed + number_of_cyclist_killed) AS pedestrians_cyclists_killed
FROM crashes
WHERE crash_time <> '00:00'
GROUP BY hour
ORDER BY hour;
