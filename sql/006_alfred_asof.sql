CREATE MACRO IF NOT EXISTS analytics.alfred_asof(as_of_date) AS TABLE
SELECT series_id,observation_date,realtime_start,realtime_end,value
FROM market.alfred_observations
WHERE realtime_start<=CAST(as_of_date AS DATE) AND realtime_end>=CAST(as_of_date AS DATE)
AND observation_date<=CAST(as_of_date AS DATE);
INSERT INTO ops.schema_migrations(version) VALUES ('006_alfred_asof') ON CONFLICT DO NOTHING;
