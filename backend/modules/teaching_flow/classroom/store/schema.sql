-- 课堂正式版 sqlite 结构（设计文档 §3 的逐字落地）
-- 口径：只加不删。新版本迁移只能追加 IF NOT EXISTS / 带条件判断的 ALTER，
-- 任何 DROP / 重建 / 改名都是破坏性迁移（学生会丢进度），明确禁止。
-- 迁移版本记在 meta.schema_version（见 db.py:migrate）。

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS profiles (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS courses (
    id          TEXT PRIMARY KEY,
    title       TEXT,
    subject     TEXT,
    source      TEXT,                        -- 'run' | 'import'
    run_dir     TEXT,
    source_path TEXT,
    created_at  TEXT,
    updated_at  TEXT
);

CREATE TABLE IF NOT EXISTS units (
    id          TEXT PRIMARY KEY,
    course_id   TEXT REFERENCES courses(id) ON DELETE CASCADE,
    chapter     TEXT,
    title       TEXT,
    order_index INTEGER,
    pptx_path   TEXT,
    slides      INTEGER,
    est_sec     REAL,
    plan_source TEXT,                         -- 'llm' | 'rule' | ''
    prepared_at TEXT
);

CREATE TABLE IF NOT EXISTS sessions (
    id             TEXT PRIMARY KEY,
    unit_id        TEXT,
    profile_id     TEXT,
    status         TEXT,                      -- active | paused | ended
    started_at     TEXT,
    ended_at       TEXT,
    elapsed_sec    REAL,
    position_slide INTEGER,
    position_unit  INTEGER,
    comprehension  TEXT,                      -- JSON：unit_id -> confirmed|vague|confused
    qa_count       INTEGER
);

CREATE TABLE IF NOT EXISTS progress (
    profile_id TEXT,
    unit_id    TEXT,
    percent    REAL,
    last_slide INTEGER,
    last_unit  INTEGER,
    study_sec  REAL,
    updated_at TEXT,
    PRIMARY KEY (profile_id, unit_id)
);

CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT,
    ts         TEXT,
    kind       TEXT,
    payload    TEXT
);

-- 出片任务（课堂这边的"发起 → 跑 flow.py → 登记课程"账本）。
-- stage 是进度阶段（S0…S5），scope_stage 才是用户选的学段 —— 两件事同名会让人在
-- 排障时把 "S3" 当成学段去找，所以列名分开写。
CREATE TABLE IF NOT EXISTS generations (
    id          TEXT PRIMARY KEY,
    goal        TEXT,                        -- 用户当初写下的那一句话
    scope_stage TEXT,                        -- 学段（flow.py --stage）
    subject     TEXT,                        -- 学科（留空 = 让链路按原话推断）
    term        TEXT,                        -- long | short
    level       TEXT,                        -- beginner | intermediate（入库保留接口语义值）
    status      TEXT,                        -- queued|running|succeeded|failed|cancelled|interrupted
    mode        TEXT,                        -- real | mock
    stage       TEXT,                        -- 进度阶段 S0…S5
    stage_label TEXT,
    percent     REAL,
    log_tail    TEXT,                        -- JSON 数组：最后 40 行，首行是命令行原文
    created_at  TEXT,
    started_at  TEXT,
    finished_at TEXT,
    elapsed_sec REAL,
    result      TEXT,                        -- JSON：course_id / course_title / pptx / scan
    error       TEXT
);

-- 模型服务商中枢（服务商 / 密钥 / 默认模型的本地真源）。
-- 为什么不继续用 .env：.env 只能描述"此刻是哪一家"，而页面要的是"列出我配过的全部 +
-- 选一家当默认"，那是多行数据。api_key 存明文是必须的（请求头和出片子进程都要原文），
-- 对外一律由 modelconfig.public_provider() 掩成后 4 位 —— 明文绝不出 HTTP。
CREATE TABLE IF NOT EXISTS model_providers (
    id            TEXT PRIMARY KEY,          -- 'pv-xxxxxxxx'
    name          TEXT NOT NULL,             -- 界面上显示的名字
    kind          TEXT NOT NULL,             -- deepseek|openai|ollama|openrouter|custom
    base_url      TEXT NOT NULL,             -- OpenAI 兼容端点（拉模型时再拼 /models）
    api_key       TEXT,                      -- 明文：只给请求头与子进程用
    models_json   TEXT,                      -- JSON 数组：缓存的模型清单
    models_source TEXT,                      -- provider（拉回来的）| manual（手填）
    created_at    TEXT,
    updated_at    TEXT
);

-- 全局单选的设置项（目前就两条：default_provider_id / default_model）。
-- 做成键值表而不是给 model_providers 加一列 is_default：默认是"库这一级的设置"，
-- 挂在服务商行上会让"删掉默认那家"变成一次跨行更新，漏一处就留下两个默认。
CREATE TABLE IF NOT EXISTS app_settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);

-- 交互式课程生成会话（多轮对话提问 -> 需求确认 -> 课程大纲生成与编辑 -> 单元课程安排设计 -> 存入课程库）
CREATE TABLE IF NOT EXISTS course_builder_sessions (
    id                TEXT PRIMARY KEY,          -- 'cb-xxxxxxxxxxxx'
    title             TEXT,                      -- 课程标题
    phase             TEXT NOT NULL,             -- 'clarifying' | 'confirming_requirements' | 'editing_outline' | 'ready_for_ppt'
    messages_json     TEXT NOT NULL,             -- JSON 数组：对话历史与工具调用记录
    requirements_json TEXT,                      -- JSON 对象：整理/确认后的课程需求
    outline_json      TEXT,                      -- JSON 对象：结构化课程大纲（章 -> 单元）
    outline_path      TEXT,                      -- 落盘的结构化大纲文件路径
    run_dir           TEXT,                      -- 对应的 TeachingFlow/runs/... 目录
    course_id         TEXT,                      -- 存入 courses 表后的课程 id
    unit_designs_count INTEGER DEFAULT 0,        -- 已生成的单元课程安排设计数量（内容对用户隐藏）
    task_kind         TEXT,                      -- 'outline' | 'design'：当前后台任务
    task_status       TEXT,                      -- 'running' | 'succeeded' | 'failed' | 'interrupted'
    task_stage        TEXT,                      -- 给人看的一句话（"第 2/3 章「…」"）
    task_percent      REAL,
    task_error        TEXT,
    task_log          TEXT,                      -- JSON 数组：最后几十行
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);

-- 渐进式单课 PPT 生成任务（按单元生成，不一次性生成过多 PPT）
CREATE TABLE IF NOT EXISTS unit_ppt_jobs (
    id           TEXT PRIMARY KEY,               -- 'up-xxxxxxxxxxxx'
    course_id    TEXT NOT NULL,
    unit_id      TEXT NOT NULL,
    unit_title   TEXT,
    status       TEXT NOT NULL,                  -- 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled' | 'interrupted'
    mode         TEXT,                           -- 'real' | 'mock'
    stage        TEXT,                           -- 'S3' | 'S4a' | 'S4' | 'S5' | 'prepare'
    stage_label  TEXT,
    percent      REAL,
    log_tail     TEXT,                           -- JSON 数组
    pptx_path    TEXT,
    slides       INTEGER,
    error        TEXT,
    created_at   TEXT NOT NULL,
    started_at   TEXT,
    finished_at  TEXT,
    elapsed_sec  REAL
);

-- 索引只服务三类真实查询：按课程取单元、按"档案+单元"找可续学会话、按会话读事件，
-- 以及出片页那一句"现在有没有任务在跑"（全局单并发的判据）。
CREATE INDEX IF NOT EXISTS idx_units_course ON units(course_id, order_index);
CREATE INDEX IF NOT EXISTS idx_sessions_resume ON sessions(profile_id, unit_id, status);
CREATE INDEX IF NOT EXISTS idx_events_session ON events(session_id, id);
CREATE INDEX IF NOT EXISTS idx_generations_status ON generations(status, created_at);
CREATE INDEX IF NOT EXISTS idx_unit_ppt_jobs_course ON unit_ppt_jobs(course_id, status, created_at);

-- ===========================================================================
-- 版本 5：助教 Agent / 学情层（13 张表）
-- 从 feature/assistant-agent (ab7bd33) 迁移而来。口径同前：全 IF NOT EXISTS。
-- ===========================================================================

CREATE TABLE IF NOT EXISTS questions (
    id            TEXT PRIMARY KEY,
    unit_id       TEXT,
    course_id     TEXT,
    type          TEXT,        -- choice | fill | judge | short | calc
    stem          TEXT,
    options       TEXT,        -- JSON [{"key":"A","text":"..."}]
    answer        TEXT,        -- 参考答案原文（主观题）
    answer_key    TEXT,        -- 客观题：'A' | '对' | 填空文本
    intent        TEXT,        -- 这题考什么（供伪问题反向匹配）
    rubric        TEXT,        -- JSON 要点表
    step_model    TEXT,        -- JSON 步骤模型（calc/proof）
    kp            TEXT,        -- JSON 快照；真源是 kp_nodes
    difficulty    TEXT,        -- easy | medium | hard
    score         REAL,
    source        TEXT,
    status        TEXT,        -- draft | pending_review | available | retired
    quality_flag  TEXT,        -- ok | suspect（助教唯一可写字段）
    quality_note  TEXT,
    gen_meta      TEXT,        -- JSON {model,params,seed,job_id}
    approved_by   TEXT,
    approved_at   TEXT,
    created_at    TEXT
);
CREATE TABLE IF NOT EXISTS kp_nodes (
    id          TEXT PRIMARY KEY,
    course_id   TEXT,
    unit_id     TEXT,
    name        TEXT,
    aliases     TEXT,
    kind        TEXT,
    difficulty  TEXT,
    order_index INTEGER
);
CREATE TABLE IF NOT EXISTS kp_edges (
    src_kp TEXT,
    dst_kp TEXT,
    kind   TEXT,                   -- prerequisite | part_of | related
    PRIMARY KEY (src_kp, dst_kp, kind)
);
CREATE TABLE IF NOT EXISTS assignments (
    id           TEXT PRIMARY KEY,
    profile_id   TEXT,
    unit_id      TEXT,
    title        TEXT,
    question_ids TEXT,             -- JSON 顺序数组
    status       TEXT,             -- open | submitted | graded
    created_at   TEXT,
    due_at       TEXT
);
CREATE TABLE IF NOT EXISTS submissions (
    id            TEXT PRIMARY KEY,
    assignment_id TEXT,
    profile_id    TEXT,
    question_id   TEXT,
    answer        TEXT,
    score         REAL,
    max_score     REAL,
    verdict       TEXT,            -- correct | partial | wrong | suspect
    point_hits    TEXT,            -- JSON 逐要点判定
    step_align    TEXT,            -- JSON 逐步对齐
    verifier      TEXT,            -- JSON 校验结论
    graded_by     TEXT,            -- auto | llm
    degraded      INTEGER,
    regrade_of    TEXT,            -- 上一次判分的 submission_id
    graded_at     TEXT
);
CREATE TABLE IF NOT EXISTS mistakes (
    profile_id     TEXT,
    question_id    TEXT,
    unit_id        TEXT,
    kp             TEXT,           -- JSON 快照
    wrong_times    INTEGER,
    evidence_count INTEGER,
    last_wrong_at  TEXT,
    status         TEXT,           -- open | reviewing | mastered
    PRIMARY KEY (profile_id, question_id)
);
CREATE TABLE IF NOT EXISTS weak_points (
    profile_id TEXT,
    kp         TEXT,
    attempts   INTEGER,
    wrong      INTEGER,
    p_mastery  REAL,               -- BKT 后验
    alpha      REAL,
    beta       REAL,
    score_rate REAL,
    level      TEXT,               -- weak | normal | strong
    updated_at TEXT,
    PRIMARY KEY (profile_id, kp)
);
CREATE TABLE IF NOT EXISTS reports (
    id         TEXT PRIMARY KEY,
    scope      TEXT,               -- personal
    profile_id TEXT,
    course_id  TEXT,
    period     TEXT,               -- 'W03' | '2026-W47'
    week_start TEXT,
    week_end   TEXT,
    payload    TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS qa_sessions (
    id              TEXT PRIMARY KEY,
    profile_id      TEXT,
    unit_id         TEXT,
    level           TEXT,          -- basic | advanced
    strategy_policy TEXT,          -- auto | fixed:<strategy>
    created_at      TEXT,
    updated_at      TEXT
);
CREATE TABLE IF NOT EXISTS qa_turns (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    qa_id      TEXT,
    ts         TEXT,
    role       TEXT,               -- student | assistant
    text       TEXT,
    reasoning  TEXT,
    strategy   TEXT,
    citations  TEXT,
    leak_guard TEXT,
    refs       TEXT,
    kind       TEXT
);
CREATE TABLE IF NOT EXISTS pedagogy_experiences (
    id             TEXT PRIMARY KEY,
    scope          TEXT,           -- global | course | kp
    course_id      TEXT,
    kp             TEXT,
    situation      TEXT,
    strategy       TEXT,
    outcome_delta  REAL,
    evidence_count INTEGER,
    source_qa_id   TEXT,
    created_at     TEXT
);
CREATE TABLE IF NOT EXISTS agent_traces (
    id          TEXT PRIMARY KEY,
    ts          TEXT,
    profile_id  TEXT,
    mode        TEXT,              -- grader | tutor
    goal_type   TEXT,
    goal_text   TEXT,
    steps       TEXT,              -- JSON [{reason,tool,args_digest,result_digest}]
    outcome     TEXT,              -- done | escalate | partial
    budget_used INTEGER,
    budget_max  INTEGER
);
CREATE TABLE IF NOT EXISTS verifier_runs (
    id           TEXT PRIMARY KEY,
    trace_id     TEXT,
    subject_kind TEXT,             -- submission | assignment | mistake | report
    subject_id   TEXT,
    verifier     TEXT,
    ok           INTEGER,
    why          TEXT,
    payload      TEXT,
    ts           TEXT
);

-- 版本 5 的索引
CREATE INDEX IF NOT EXISTS idx_assignments_profile ON assignments(profile_id, unit_id, status);
CREATE INDEX IF NOT EXISTS idx_kp_edges_dst ON kp_edges(dst_kp, kind);
CREATE INDEX IF NOT EXISTS idx_kp_nodes_course ON kp_nodes(course_id, kind);
CREATE INDEX IF NOT EXISTS idx_mistakes_profile ON mistakes(profile_id, status);
CREATE INDEX IF NOT EXISTS idx_qa_turns_qa ON qa_turns(qa_id, id);
CREATE INDEX IF NOT EXISTS idx_questions_kp ON questions(unit_id, kp);
CREATE INDEX IF NOT EXISTS idx_questions_unit ON questions(unit_id, status, quality_flag);
CREATE INDEX IF NOT EXISTS idx_submissions_assignment ON submissions(assignment_id, question_id);
CREATE INDEX IF NOT EXISTS idx_submissions_profile ON submissions(profile_id, graded_at);
CREATE INDEX IF NOT EXISTS idx_verifier_runs_subject ON verifier_runs(subject_kind, subject_id);
CREATE INDEX IF NOT EXISTS idx_weak_points_profile ON weak_points(profile_id, level);
