from contextlib import contextmanager
from pathlib import Path
import sqlite3
from datetime import datetime, timezone
from .teaching_schema import TEACHING_SCHEMA
from .retrieval.schema import RETRIEVAL_SCHEMA


SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL,
    email_normalized TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_sessions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id),
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_auth_sessions_user ON auth_sessions(user_id);
CREATE TABLE IF NOT EXISTS student_profiles (
    user_id TEXT PRIMARY KEY REFERENCES users(id),
    stage TEXT, grade TEXT, stage_description TEXT,
    teaching_preferences_json TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(teaching_preferences_json) AND json_type(teaching_preferences_json)='array'),
    presentation_preferences_json TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(presentation_preferences_json) AND json_type(presentation_preferences_json)='array'),
    teaching_pace TEXT CHECK(teaching_pace IS NULL OR teaching_pace IN ('slow','standard','compact')),
    interaction_frequency TEXT CHECK(interaction_frequency IS NULL OR interaction_frequency IN ('key_points','balanced','frequent')),
    reinforcement_preferences_json TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(reinforcement_preferences_json) AND json_type(reinforcement_preferences_json)='array'),
    preference_notes TEXT CHECK(preference_notes IS NULL OR length(preference_notes)<=300),
    revision INTEGER NOT NULL DEFAULT 1 CHECK(revision>=1),
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS student_subject_profiles (
    user_id TEXT NOT NULL REFERENCES users(id),
    subject TEXT NOT NULL, level TEXT, description TEXT,
    ability_ratings_json TEXT NOT NULL DEFAULT '{}' CHECK(json_valid(ability_ratings_json) AND json_type(ability_ratings_json)='object'),
    updated_at TEXT NOT NULL,
    PRIMARY KEY(user_id,subject)
);
INSERT OR IGNORE INTO meta(key,value) VALUES ('schema_version','1');
"""


class Database:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        try:
            yield connection
        finally:
            connection.close()

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as connection:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1, 2, 3):
                raise RuntimeError("Unsupported account database version")
            # This service never opens or migrates the legacy classroom database.
            if version == 0 and connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchone():
                raise RuntimeError("Refusing to initialize over an existing non-account database")
            if version in (1, 2):
                backup_dir = self.path.parent / "backups"
                backup_dir.mkdir(parents=True, exist_ok=True)
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
                prefix = "before-teaching-v2" if version == 1 else "before-retrieval-v3"
                backup = sqlite3.connect(backup_dir / f"{prefix}-{stamp}.sqlite")
                try:
                    connection.backup(backup)
                finally:
                    backup.close()
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript(SCHEMA)
            connection.executescript("BEGIN IMMEDIATE;\n" + TEACHING_SCHEMA + "\n" + RETRIEVAL_SCHEMA + "\nUPDATE meta SET value='3' WHERE key='schema_version';\nPRAGMA user_version=3;\nCOMMIT;")
            connection.commit()
