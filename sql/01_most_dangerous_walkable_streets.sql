-- The 20 walkable streets with the most pedestrian and cyclist crashes per mile (last 2 years).
-- Uses the street segment each crash was matched to, so it only covers boroughs
-- already loaded into street_segments.
WITH people_hurt AS (
    -- Crashes where at least one pedestrian or cyclist was injured or killed.
    SELECT segment_id
    FROM crashes
    WHERE segment_id IS NOT NULL
      AND number_of_pedestrians_injured + number_of_pedestrians_killed
        + number_of_cyclist_injured + number_of_cyclist_killed > 0
),
street_lengths AS (
    -- Total length of each named street, in miles (streets only, not sidewalks or paths).
    SELECT borough, name, SUM(length_m) / 1609.34 AS miles
    FROM street_segments
    WHERE is_street AND name IS NOT NULL
    GROUP BY borough, name
)
SELECT
    seg.borough,
    seg.name AS street,
    COUNT(*) AS crashes,
    ROUND(l.miles::numeric, 2) AS miles,
    ROUND((COUNT(*) / l.miles)::numeric, 1) AS crashes_per_mile
FROM people_hurt h
JOIN street_segments seg ON seg.segment_id = h.segment_id
JOIN street_lengths l ON l.borough = seg.borough AND l.name = seg.name
WHERE l.miles >= 0.25   -- skip very short streets, where one crash looks huge
GROUP BY seg.borough, seg.name, l.miles
ORDER BY crashes_per_mile DESC
LIMIT 20;
