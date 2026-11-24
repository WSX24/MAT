"""Version 2: additive teaching schema; legacy classroom DB is never migrated implicitly."""

TEACHING_SCHEMA = """
CREATE TABLE IF NOT EXISTS courses (
 id TEXT PRIMARY KEY, owner_user_id TEXT NOT NULL REFERENCES users(id),
 title TEXT NOT NULL, subject TEXT, goal TEXT, stage TEXT,
 source TEXT NOT NULL DEFAULT 'builder', run_dir TEXT, source_path TEXT,
 outline_json TEXT NOT NULL CHECK(json_valid(outline_json)),
 locked_at TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_courses_owner ON courses(owner_user_id,created_at);
CREATE TABLE IF NOT EXISTS units (
 id TEXT PRIMARY KEY, course_id TEXT NOT NULL REFERENCES courses(id),
 chapter TEXT, chapter_id TEXT, title TEXT NOT NULL, order_index INTEGER NOT NULL,
 plan_unit_id TEXT NOT NULL, knowledge_json TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(knowledge_json)),
 pptx_path TEXT, deck_dir TEXT, slides INTEGER DEFAULT 0, est_sec REAL,
 plan_source TEXT, prepared_at TEXT,
 ppt_status TEXT NOT NULL DEFAULT 'not_started', script_status TEXT NOT NULL DEFAULT 'not_started',
 UNIQUE(course_id,order_index)
);
CREATE TABLE IF NOT EXISTS unit_designs (
 unit_id TEXT PRIMARY KEY REFERENCES units(id), design_json TEXT NOT NULL CHECK(json_valid(design_json)),
 content_hash TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS course_builder_sessions (
 id TEXT PRIMARY KEY, owner_user_id TEXT NOT NULL REFERENCES users(id),
 title TEXT, phase TEXT NOT NULL, messages_json TEXT NOT NULL DEFAULT '[]',
 requirements_json TEXT, outline_json TEXT, profile_json TEXT NOT NULL DEFAULT '{}',
 outline_path TEXT, run_dir TEXT, course_id TEXT REFERENCES courses(id),
 revision INTEGER NOT NULL DEFAULT 1, unit_designs_count INTEGER DEFAULT 0,
 task_kind TEXT, task_status TEXT, task_stage TEXT, task_percent REAL DEFAULT 0,
 task_error TEXT, task_log TEXT NOT NULL DEFAULT '[]',
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_builder_owner ON course_builder_sessions(owner_user_id,updated_at);
CREATE TABLE IF NOT EXISTS profile_snapshots (
 id TEXT PRIMARY KEY, owner_user_id TEXT NOT NULL REFERENCES users(id),
 unit_id TEXT NOT NULL REFERENCES units(id), profile_revision INTEGER NOT NULL,
 design_json TEXT NOT NULL, payload_json TEXT NOT NULL CHECK(json_valid(payload_json)),
 sources_json TEXT NOT NULL DEFAULT '[]', selection_policy_json TEXT NOT NULL,
 created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS preparation_jobs (
 id TEXT PRIMARY KEY, owner_user_id TEXT NOT NULL REFERENCES users(id),
 course_id TEXT NOT NULL REFERENCES courses(id), unit_id TEXT NOT NULL REFERENCES units(id),
 snapshot_id TEXT NOT NULL REFERENCES profile_snapshots(id),
 status TEXT NOT NULL, ppt_status TEXT NOT NULL, script_status TEXT NOT NULL,
 stage TEXT, percent REAL NOT NULL DEFAULT 0, error TEXT, degraded INTEGER NOT NULL DEFAULT 0,
 work_dir TEXT, pptx_path TEXT, deck_dir TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_one_preparation_per_unit ON preparation_jobs(unit_id)
 WHERE status IN ('queued','running');
CREATE INDEX IF NOT EXISTS idx_preparation_owner ON preparation_jobs(owner_user_id,created_at);
CREATE TABLE IF NOT EXISTS artifacts (
 id TEXT PRIMARY KEY, owner_user_id TEXT NOT NULL REFERENCES users(id),
 unit_id TEXT NOT NULL REFERENCES units(id), job_id TEXT REFERENCES preparation_jobs(id),
 kind TEXT NOT NULL, path TEXT NOT NULL, created_at TEXT NOT NULL,
 UNIQUE(job_id,kind)
);
CREATE TABLE IF NOT EXISTS sessions (
 id TEXT PRIMARY KEY, owner_user_id TEXT NOT NULL REFERENCES users(id),
 unit_id TEXT NOT NULL UNIQUE REFERENCES units(id), profile_id TEXT NOT NULL REFERENCES users(id),
 status TEXT NOT NULL DEFAULT 'paused', started_at TEXT NOT NULL, ended_at TEXT,
 elapsed_sec REAL NOT NULL DEFAULT 0, position_slide INTEGER DEFAULT 0, position_unit INTEGER DEFAULT 0,
 comprehension TEXT DEFAULT '{}', qa_count INTEGER DEFAULT 0,
 completion_reason TEXT, checkpoint_json TEXT,
 CHECK(status IN ('active','paused','ended'))
);
CREATE TABLE IF NOT EXISTS progress (
 profile_id TEXT NOT NULL REFERENCES users(id), unit_id TEXT NOT NULL REFERENCES units(id),
 percent REAL, last_slide INTEGER, last_unit INTEGER, study_sec REAL, updated_at TEXT,
 PRIMARY KEY(profile_id,unit_id)
);
CREATE TABLE IF NOT EXISTS events (
 id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT REFERENCES sessions(id),
 ts TEXT, kind TEXT, payload TEXT
);
CREATE TABLE IF NOT EXISTS classroom_events (
 session_id TEXT NOT NULL REFERENCES sessions(id), seq INTEGER NOT NULL,
 offset_ms INTEGER NOT NULL, kind TEXT NOT NULL, payload_json TEXT NOT NULL CHECK(json_valid(payload_json)),
 created_at TEXT NOT NULL, PRIMARY KEY(session_id,seq)
);
CREATE TABLE IF NOT EXISTS classroom_reports (
 session_id TEXT PRIMARY KEY REFERENCES sessions(id), owner_user_id TEXT NOT NULL REFERENCES users(id),
 unit_id TEXT NOT NULL REFERENCES units(id), report_json TEXT NOT NULL CHECK(json_valid(report_json)),
 created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS learning_records (
 id TEXT PRIMARY KEY, owner_user_id TEXT NOT NULL REFERENCES users(id),
 course_id TEXT NOT NULL REFERENCES courses(id), unit_id TEXT NOT NULL REFERENCES units(id),
 session_id TEXT NOT NULL UNIQUE REFERENCES sessions(id),
 knowledge_json TEXT NOT NULL, details_json TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_learning_owner ON learning_records(owner_user_id,created_at);
CREATE TABLE IF NOT EXISTS learning_stats (
 owner_user_id TEXT PRIMARY KEY REFERENCES users(id), completed_lessons INTEGER NOT NULL DEFAULT 0,
 study_sec REAL NOT NULL DEFAULT 0, qa_count INTEGER NOT NULL DEFAULT 0,
 reexplain_count INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS learning_summaries (
 owner_user_id TEXT NOT NULL REFERENCES users(id), subject TEXT NOT NULL,
 summary_text TEXT NOT NULL, sources_json TEXT NOT NULL, updated_at TEXT NOT NULL,
 PRIMARY KEY(owner_user_id,subject)
);
CREATE TRIGGER IF NOT EXISTS immutable_unit_design BEFORE UPDATE ON unit_designs
BEGIN SELECT RAISE(ABORT,'teaching design is immutable'); END;
CREATE TRIGGER IF NOT EXISTS immutable_course_outline BEFORE UPDATE OF outline_json,locked_at ON courses
WHEN NEW.outline_json != OLD.outline_json OR NEW.locked_at != OLD.locked_at
BEGIN SELECT RAISE(ABORT,'course outline is immutable'); END;
CREATE TRIGGER IF NOT EXISTS immutable_snapshot BEFORE UPDATE ON profile_snapshots
BEGIN SELECT RAISE(ABORT,'profile snapshot is immutable'); END;
CREATE TRIGGER IF NOT EXISTS immutable_classroom_event BEFORE UPDATE ON classroom_events
BEGIN SELECT RAISE(ABORT,'classroom history is immutable'); END;
"""
