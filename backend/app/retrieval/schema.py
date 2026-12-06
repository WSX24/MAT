"""Schema 3: durable, rebuildable learning retrieval indexes."""

RETRIEVAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS learning_index_jobs (
 id TEXT PRIMARY KEY,
 owner_user_id TEXT NOT NULL REFERENCES users(id),
 record_id TEXT NOT NULL REFERENCES learning_records(id),
 source_hash TEXT NOT NULL,
 index_version TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','running','ready','failed')),
 attempts INTEGER NOT NULL DEFAULT 0 CHECK(attempts>=0),
 last_error TEXT,
 created_at TEXT NOT NULL,
 updated_at TEXT NOT NULL,
 UNIQUE(record_id,source_hash,index_version)
);
CREATE INDEX IF NOT EXISTS idx_learning_index_pending
 ON learning_index_jobs(index_version,status,updated_at);
CREATE INDEX IF NOT EXISTS idx_learning_index_owner
 ON learning_index_jobs(owner_user_id,record_id,index_version);
CREATE TABLE IF NOT EXISTS learning_chunks (
 id TEXT PRIMARY KEY,
 index_job_id TEXT NOT NULL REFERENCES learning_index_jobs(id),
 owner_user_id TEXT NOT NULL REFERENCES users(id),
 record_id TEXT NOT NULL REFERENCES learning_records(id),
 session_id TEXT NOT NULL REFERENCES sessions(id),
 kind TEXT NOT NULL CHECK(kind IN ('overview','narration','qa','question','reexplain')),
 source_locator_json TEXT NOT NULL CHECK(json_valid(source_locator_json)),
 text TEXT NOT NULL,
 content_hash TEXT NOT NULL,
 index_version TEXT NOT NULL,
 ordinal INTEGER NOT NULL CHECK(ordinal>=0),
 created_at TEXT NOT NULL,
 UNIQUE(index_job_id,ordinal)
);
CREATE INDEX IF NOT EXISTS idx_learning_chunks_owner
 ON learning_chunks(owner_user_id,record_id,index_version);
"""
