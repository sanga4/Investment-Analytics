CREATE TABLE IF NOT EXISTS raw.source_blob_chunks (
 sha256 VARCHAR, chunk_number INTEGER, gzip_base64 VARCHAR NOT NULL, PRIMARY KEY(sha256,chunk_number)
);
INSERT INTO ops.schema_migrations(version) VALUES ('005_source_archive') ON CONFLICT DO NOTHING;
