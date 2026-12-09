CREATE TABLE IF NOT EXISTS memory_vectors (
    provider TEXT NOT NULL, model_id TEXT NOT NULL, dim INTEGER NOT NULL,
    doc_schema_version INTEGER NOT NULL, role TEXT NOT NULL, memory_id TEXT NOT NULL,
    revision INTEGER NOT NULL, text_sha256 TEXT NOT NULL, embedding BLOB NOT NULL,
    PRIMARY KEY (provider,model_id,dim,doc_schema_version,role,memory_id,revision,text_sha256)
) WITHOUT ROWID;
