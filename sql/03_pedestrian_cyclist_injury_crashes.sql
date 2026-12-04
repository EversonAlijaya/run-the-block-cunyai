-- NYC crashes in the last 2 years where at least one pedestrian or cyclist was injured or killed.
SELECT
    crash_date,
    crash_time,
    borough,
    on_street_name,
    cross_street_name,
    number_of_pedestrians_injured,
    number_of_pedestrians_killed,
    number_of_cyclist_injured,
    number_of_cyclist_killed
FROM crashes
WHERE number_of_pedestrians_injured > 0
   OR number_of_pedestrians_killed  > 0
   OR number_of_cyclist_injured     > 0
   OR number_of_cyclist_killed      > 0
ORDER BY crash_date DESC, crash_time DESC;
