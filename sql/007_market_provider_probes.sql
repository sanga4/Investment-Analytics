CREATE TABLE IF NOT EXISTS ops.provider_probes (probe_id UUID PRIMARY KEY DEFAULT uuid(), provider_id VARCHAR, dataset VARCHAR, status VARCHAR, detail VARCHAR, checked_at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS ops.futures_cost_estimates (estimate_id UUID PRIMARY KEY DEFAULT uuid(), dataset VARCHAR, symbols VARCHAR, schema_name VARCHAR, start_date DATE, end_date DATE, estimated_usd DOUBLE, checked_at TIMESTAMPTZ DEFAULT now());
INSERT INTO ops.schema_migrations(version) VALUES ('007_market_provider_probes') ON CONFLICT DO NOTHING;
