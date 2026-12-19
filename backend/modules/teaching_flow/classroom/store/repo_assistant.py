"""助教 Agent 的 sqlite 读写（与 `repo.py` 同层，独立成文件）。

为什么不像其他表那样塞进 `repo.py`
----------------------------------
`repo.py` 已经 21KB、护着 613 条课堂主线用例，而且只服务「课程/单元/会话/进度」这条线。
助教是**另一条业务线**（题库/作业/作答/错题/答疑），13 张表，混进去会让那个文件
从"读得完"变成"只能搜"。同层拆文件，依赖方向不变（`app` → `store`），风险更小。

分层线：**本文件只做单表/简单联表读写**；跨表计算（BKT 回放、溯源、学周）
在 `agents/assistant/analysis.py`。这样 `store/` 里没有业务规则，
`agents/` 里没有裸 SQL 拼字符串。
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime
from typing import Any


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _loads(raw: Any, default: Any) -> Any:
    if raw in (None, ""):
        return default
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def _str_list(raw: Any) -> list[str]:
    val = _loads(raw, None)
    if isinstance(val, list):
        return [str(x) for x in val if str(x).strip()]
    if isinstance(raw, str) and raw.strip():
        return [raw.strip()]
    return []


# ===========================================================================
# 题库
# ===========================================================================

#: 学生可见的字段（**永不含** answer / answer_key / rubric / step_model）
PUBLIC_FIELDS = ("id", "unit_id", "type", "stem", "options", "kp", "difficulty",
                 "score", "status", "quality_flag")


def insert_question(conn: sqlite3.Connection, item: dict, *,
                    unit_id: str = "", course_id: str = "") -> str:
    """入库一道题。调用方负责先过 `verifiers`（本函数不做校验）。"""
    qid = str(item.get("id") or _new_id("q"))
    conn.execute(
        "INSERT INTO questions(id, unit_id, course_id, type, stem, options, answer,"
        " answer_key, intent, rubric, step_model, kp, difficulty, score, source,"
        " status, quality_flag, quality_note, gen_meta, approved_by, approved_at,"
        " created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            qid,
            unit_id or item.get("unit_id") or "",
            course_id or item.get("course_id") or "",
            str(item.get("type") or "").strip(),
            str(item.get("stem") or "").strip(),
            _dumps(item.get("options") or []),
            str(item.get("answer") or ""),
            str(item.get("answer_key") or ""),
            str(item.get("intent") or ""),
            _dumps(item.get("rubric") or []),
            _dumps(item.get("step_model") or {}),
            _dumps(_as_str_list(item.get("kp"))),
            str(item.get("difficulty") or ""),
            float(item.get("score") or 0),
            str(item.get("source") or "imported"),
            str(item.get("status") or "available"),
            str(item.get("quality_flag") or "ok"),
            str(item.get("quality_note") or ""),
            _dumps(item.get("gen_meta") or {}),
            str(item.get("approved_by") or ""),
            str(item.get("approved_at") or ""),
            _now(),
        ),
    )
    return qid


def get_question(conn: sqlite3.Connection, question_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM questions WHERE id=?", (question_id,)).fetchone()
    return _decode_question(row) if row is not None else None


def list_questions(conn: sqlite3.Connection, *, unit_id: str = "", kp: str = "",
                   qtype: str = "", quality: str = "", status: str = "available",
                   limit: int = 50, offset: int = 0) -> list[dict]:
    """题库列表。默认只给 `available` —— 学生侧调用方不用记得过滤。"""
    sql = ["SELECT * FROM questions WHERE 1=1"]
    args: list[Any] = []
    if unit_id:
        sql.append("AND unit_id=?")
        args.append(unit_id)
    if qtype:
        sql.append("AND type=?")
        args.append(qtype)
    if quality:
        sql.append("AND quality_flag=?")
        args.append(quality)
    else:
        # 默认排除存疑题：学生侧的题库列表不该看到"答案有误"的题。
        # 要专门看它们就显式传 quality=suspect。
        sql.append("AND (quality_flag IS NULL OR quality_flag != 'suspect')")
    if status:
        sql.append("AND status=?")
        args.append(status)
    if kp:
        # kp 过滤必须发生在 ORDER/LIMIT 之前。旧实现先 LIMIT 再在 Python 过滤，
        # 目标题不在第一批时就会“库里有题、接口却返回空”。
        sql.append("AND EXISTS (SELECT 1 FROM json_each(questions.kp) AS je WHERE je.value=?)")
        args.append(kp)
    sql.append("ORDER BY CASE difficulty WHEN 'easy' THEN 0 WHEN 'medium' THEN 1"
               " WHEN 'hard' THEN 2 ELSE 3 END, id ASC")
    sql.append("LIMIT ? OFFSET ?")
    args.extend([max(1, min(int(limit), 200)), max(0, int(offset))])
    rows = conn.execute(" ".join(sql), args).fetchall()
    return [_decode_question(r) for r in rows]


def count_questions(conn: sqlite3.Connection, **filters: Any) -> int:
    """计数必须和 `list_questions` 用同一套过滤条件，否则 `total` 和 `items` 对不上。"""
    sql = ["SELECT COUNT(*) AS n FROM questions WHERE 1=1"]
    args: list[Any] = []
    for col in ("unit_id", "type", "status"):
        val = filters.get(col) or ""
        if val:
            sql.append(f"AND {col}=?")
            args.append(val)
    quality = filters.get("quality") or ""
    if quality:
        sql.append("AND quality_flag=?")
        args.append(quality)
    else:
        sql.append("AND (quality_flag IS NULL OR quality_flag != 'suspect')")
    kp = filters.get("kp") or ""
    if kp:
        sql.append("AND EXISTS (SELECT 1 FROM json_each(questions.kp) AS je WHERE je.value=?)")
        args.append(kp)
    return int(conn.execute(" ".join(sql), args).fetchone()["n"] or 0)


def delete_question(conn: sqlite3.Connection, question_id: str) -> bool:
    """软删：`source='deleted'`。硬删会让历史 submission 指空。"""
    cur = conn.execute("UPDATE questions SET source='deleted', status='retired' WHERE id=?",
                       (question_id,))
    return cur.rowcount > 0


def set_quality(conn: sqlite3.Connection, question_id: str, *, flag: str,
                note: str = "") -> bool:
    """助教/学生**唯一**能写题库的字段（只能标可疑，不能改题）。"""
    cur = conn.execute("UPDATE questions SET quality_flag=?, quality_note=? WHERE id=?",
                       (flag, note, question_id))
    return cur.rowcount > 0


def public_view(q: dict) -> dict:
    """学生可见的题目视图：去掉答案与判分依据。"""
    out = {k: q.get(k) for k in PUBLIC_FIELDS}
    out["options"] = _loads(out.get("options"), [])
    out["kp"] = _str_list(out.get("kp"))
    return out


def _decode_question(row: sqlite3.Row) -> dict:
    d = dict(row)
    for key, default in (("options", []), ("rubric", []), ("step_model", {}),
                         ("gen_meta", {})):
        d[key] = _loads(d.get(key), default)
    d["kp"] = _str_list(d.get("kp"))
    return d


def _as_str_list(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(x) for x in raw if str(x).strip()]
    if isinstance(raw, str) and raw.strip():
        return [raw.strip()]
    return []


# ===========================================================================
# 作业
# ===========================================================================

def create_assignment(conn: sqlite3.Connection, *, profile_id: str, unit_id: str,
                      question_ids: list[str], title: str = "") -> dict:
    aid = _new_id("a")
    conn.execute(
        "INSERT INTO assignments(id, profile_id, unit_id, title, question_ids,"
        " status, created_at) VALUES(?,?,?,?,?,?,?)",
        (aid, profile_id, unit_id, title or "单元练习",
         _dumps(question_ids), "open", _now()),
    )
    return get_assignment(conn, aid) or {}


def get_assignment(conn: sqlite3.Connection, assignment_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM assignments WHERE id=?", (assignment_id,)).fetchone()
    if row is None:
        return None
    d = dict(row)
    d["question_ids"] = _str_list(d.get("question_ids"))
    return d


def list_assignments(conn: sqlite3.Connection, *, profile_id: str = "",
                     unit_id: str = "", status: str = "",
                     limit: int = 50) -> list[dict]:
    sql = ["SELECT * FROM assignments WHERE 1=1"]
    args: list[Any] = []
    if profile_id:
        sql.append("AND profile_id=?")
        args.append(profile_id)
    if unit_id:
        sql.append("AND unit_id=?")
        args.append(unit_id)
    if status:
        sql.append("AND status=?")
        args.append(status)
    sql.append("ORDER BY created_at DESC LIMIT ?")
    args.append(max(1, min(int(limit), 200)))
    out = []
    for r in conn.execute(" ".join(sql), args).fetchall():
        d = dict(r)
        d["question_ids"] = _str_list(d.get("question_ids"))
        out.append(d)
    return out


def set_assignment_status(conn: sqlite3.Connection, assignment_id: str, status: str) -> None:
    conn.execute("UPDATE assignments SET status=? WHERE id=?", (status, assignment_id))


def assignment_summary(conn: sqlite3.Connection, assignment_id: str) -> dict:
    """作业的总分/满分（已判分部分之和）。"""
    row = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(score),0) AS got,"
        " COALESCE(SUM(max_score),0) AS total FROM submissions WHERE assignment_id=?",
        (assignment_id,),
    ).fetchone()
    return {"question_count": int(row["n"] or 0),
            "score": round(float(row["got"] or 0), 2),
            "max_score": round(float(row["total"] or 0), 2)}


# ===========================================================================
# 作答
# ===========================================================================

def insert_submission(conn: sqlite3.Connection, *, assignment_id: str, profile_id: str,
                      question_id: str, answer: str, result: dict,
                      regrade_of: str = "") -> str:
    sid = _new_id("sub")
    detail = result.get("detail") or {}
    conn.execute(
        "INSERT INTO submissions(id, assignment_id, profile_id, question_id, answer,"
        " score, max_score, verdict, point_hits, step_align, verifier, graded_by,"
        " degraded, regrade_of, graded_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            sid, assignment_id, profile_id, question_id, str(answer or ""),
            result.get("score"), result.get("max_score"),
            str(result.get("verdict") or ""),
            _dumps(detail.get("points") or []),
            _dumps(detail.get("steps") or []),
            _dumps(result.get("verifier") or []),
            "llm" if not result.get("degraded") else "auto",
            1 if result.get("degraded") else 0,
            regrade_of or "",
            _now(),
        ),
    )
    return sid


def list_submissions(conn: sqlite3.Connection, *, assignment_id: str = "",
                     profile_id: str = "", question_id: str = "",
                     limit: int = 200) -> list[dict]:
    sql = ["SELECT * FROM submissions WHERE 1=1"]
    args: list[Any] = []
    for col, val in (("assignment_id", assignment_id), ("profile_id", profile_id),
                     ("question_id", question_id)):
        if val:
            sql.append(f"AND {col}=?")
            args.append(val)
    sql.append("ORDER BY graded_at DESC LIMIT ?")
    args.append(max(1, min(int(limit), 500)))
    out = []
    for r in conn.execute(" ".join(sql), args).fetchall():
        d = dict(r)
        d["point_hits"] = _loads(d.get("point_hits"), [])
        d["step_align"] = _loads(d.get("step_align"), [])
        d["verifier"] = _loads(d.get("verifier"), [])
        out.append(d)
    return out


def get_submission(conn: sqlite3.Connection, submission_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM submissions WHERE id=?", (submission_id,)).fetchone()
    if row is None:
        return None
    d = dict(row)
    for key in ("point_hits", "step_align", "verifier"):
        d[key] = _loads(d.get(key), [])
    return d


# ===========================================================================
# 答疑
# ===========================================================================

def create_qa_session(conn: sqlite3.Connection, *, profile_id: str, unit_id: str = "",
                      level: str = "basic", strategy_policy: str = "auto") -> dict:
    qa_id = _new_id("qa")
    now = _now()
    conn.execute(
        "INSERT INTO qa_sessions(id, profile_id, unit_id, level, strategy_policy,"
        " created_at, updated_at) VALUES(?,?,?,?,?,?,?)",
        (qa_id, profile_id, unit_id, level, strategy_policy, now, now),
    )
    return get_qa_session(conn, qa_id) or {}


def get_qa_session(conn: sqlite3.Connection, qa_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM qa_sessions WHERE id=?", (qa_id,)).fetchone()
    return dict(row) if row is not None else None


def touch_qa_session(conn: sqlite3.Connection, qa_id: str, **fields: Any) -> None:
    sets = ["updated_at=?"]
    args: list[Any] = [_now()]
    for key in ("level", "strategy_policy"):
        if fields.get(key):
            sets.append(f"{key}=?")
            args.append(fields[key])
    args.append(qa_id)
    conn.execute(f"UPDATE qa_sessions SET {', '.join(sets)} WHERE id=?", args)


def add_turn(conn: sqlite3.Connection, qa_id: str, *, role: str, text: str,
             reasoning: str = "", strategy: str = "", citations: Any = None,
             leak_guard: Any = None, refs: Any = None, kind: str = "answer") -> int:
    cur = conn.execute(
        "INSERT INTO qa_turns(qa_id, ts, role, text, reasoning, strategy, citations,"
        " leak_guard, refs, kind) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (qa_id, _now(), role, text, reasoning, strategy,
         _dumps(citations or []), _dumps(leak_guard or {}), _dumps(refs or {}), kind),
    )
    return int(cur.lastrowid or 0)


def list_turns(conn: sqlite3.Connection, qa_id: str, *, limit: int = 50) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM qa_turns WHERE qa_id=? ORDER BY id ASC LIMIT ?",
        (qa_id, max(1, min(int(limit), 200))),
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        for key, default in (("citations", []), ("leak_guard", {}), ("refs", {})):
            d[key] = _loads(d.get(key), default)
        out.append(d)
    return out


def recent_turns(conn: sqlite3.Connection, qa_id: str, *, limit: int = 6) -> list[dict]:
    """最近 N 轮（Q-06 多轮追问的上下文）。"""
    rows = conn.execute(
        "SELECT * FROM qa_turns WHERE qa_id=? ORDER BY id DESC LIMIT ?",
        (qa_id, max(1, int(limit))),
    ).fetchall()
    return [dict(r) for r in reversed(rows)]


# ===========================================================================
# 题目检索（答疑 / 推题用）
# ===========================================================================

def search_questions(conn: sqlite3.Connection, *, kp: str = "", qtype: str = "",
                     unit_id: str = "", exclude: list[str] | None = None,
                     limit: int = 3) -> list[dict]:
    """按 kp / 题型检索可用题。**排除存疑题** —— 拿存疑题推给学生等于教错东西。"""
    sql = ["SELECT * FROM questions WHERE status='available'"
           " AND (quality_flag IS NULL OR quality_flag != 'suspect')"]
    args: list[Any] = []
    if unit_id:
        sql.append("AND unit_id=?")
        args.append(unit_id)
    if qtype:
        sql.append("AND type=?")
        args.append(qtype)
    sql.append("ORDER BY CASE difficulty WHEN 'easy' THEN 0 WHEN 'medium' THEN 1"
               " WHEN 'hard' THEN 2 ELSE 3 END, created_at ASC")
    sql.append("LIMIT ?")
    args.append(max(1, min(int(limit) * 4, 100)))
    rows = [_decode_question(r) for r in conn.execute(" ".join(sql), args).fetchall()]
    if kp:
        rows = [q for q in rows if kp in (q.get("kp") or [])]
    if exclude:
        skip = set(exclude)
        rows = [q for q in rows if q["id"] not in skip]
    return rows[:max(1, int(limit))]


def questions_of_ids(conn: sqlite3.Connection, ids: list[str]) -> list[dict]:
    ids = [i for i in ids if i]
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    rows = conn.execute(f"SELECT * FROM questions WHERE id IN ({marks})", ids).fetchall()
    by_id = {r["id"]: _decode_question(r) for r in rows}
    return [by_id[i] for i in ids if i in by_id]      # 保持传入顺序


# ===========================================================================
# 决策轨迹
# ===========================================================================

def add_trace(conn: sqlite3.Connection, *, profile_id: str, mode: str,
              goal_type: str, goal_text: str, steps: list[dict], outcome: str,
              budget_used: int, budget_max: int) -> str:
    tid = _new_id("tr")
    conn.execute(
        "INSERT INTO agent_traces(id, ts, profile_id, mode, goal_type, goal_text,"
        " steps, outcome, budget_used, budget_max) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (tid, _now(), profile_id, mode, goal_type, goal_text,
         _dumps(steps), outcome, int(budget_used), int(budget_max)),
    )
    return tid


def list_traces(conn: sqlite3.Connection, *, profile_id: str = "", mode: str = "",
                limit: int = 50) -> list[dict]:
    sql = ["SELECT * FROM agent_traces WHERE 1=1"]
    args: list[Any] = []
    if profile_id:
        sql.append("AND profile_id=?")
        args.append(profile_id)
    if mode:
        sql.append("AND mode=?")
        args.append(mode)
    sql.append("ORDER BY ts DESC LIMIT ?")
    args.append(max(1, min(int(limit), 200)))
    out = []
    for r in conn.execute(" ".join(sql), args).fetchall():
        d = dict(r)
        d["steps"] = _loads(d.get("steps"), [])
        out.append(d)
    return out


def add_verifier_run(conn: sqlite3.Connection, *, trace_id: str, subject_kind: str,
                     subject_id: str, verifier: str, ok: bool, why: str = "",
                     payload: Any = None) -> str:
    vid = _new_id("vr")
    conn.execute(
        "INSERT INTO verifier_runs(id, trace_id, subject_kind, subject_id, verifier,"
        " ok, why, payload, ts) VALUES(?,?,?,?,?,?,?,?,?)",
        (vid, trace_id, subject_kind, subject_id, verifier, 1 if ok else 0,
         why, _dumps(payload or {}), _now()),
    )
    return vid


def list_verifier_runs(conn: sqlite3.Connection, *, subject_id: str = "",
                       limit: int = 50) -> list[dict]:
    sql = ["SELECT * FROM verifier_runs WHERE 1=1"]
    args: list[Any] = []
    if subject_id:
        sql.append("AND subject_id=?")
        args.append(subject_id)
    sql.append("ORDER BY ts DESC LIMIT ?")
    args.append(max(1, min(int(limit), 200)))
    return [dict(r) for r in conn.execute(" ".join(sql), args).fetchall()]


# ===========================================================================
# 学情报告
# ===========================================================================

def create_report(conn: sqlite3.Connection, *, scope: str, profile_id: str,
                  course_id: str, period: str, week_start: str, week_end: str,
                  payload: Any) -> str:
    rid = _new_id("rp")
    conn.execute(
        "INSERT INTO reports(id, scope, profile_id, course_id, period, week_start,"
        " week_end, payload, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (rid, scope, profile_id, course_id, period, week_start, week_end,
         _dumps(payload), _now()),
    )
    return rid


def get_report(conn: sqlite3.Connection, report_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM reports WHERE id=?", (report_id,)).fetchone()
    if row is None:
        return None
    d = dict(row)
    d["payload"] = _loads(d.get("payload"), {})
    return d


def find_report(conn: sqlite3.Connection, *, profile_id: str, course_id: str,
                period: str) -> dict | None:
    row = conn.execute(
        "SELECT * FROM reports WHERE profile_id=? AND course_id=? AND period=?"
        " ORDER BY created_at DESC LIMIT 1",
        (profile_id, course_id, period),
    ).fetchone()
    if row is None:
        return None
    d = dict(row)
    d["payload"] = _loads(d.get("payload"), {})
    return d


def list_reports(conn: sqlite3.Connection, *, profile_id: str = "",
                 course_id: str = "", limit: int = 20) -> list[dict]:
    sql = ["SELECT * FROM reports WHERE 1=1"]
    args: list[Any] = []
    if profile_id:
        sql.append("AND profile_id=?")
        args.append(profile_id)
    if course_id:
        sql.append("AND course_id=?")
        args.append(course_id)
    sql.append("ORDER BY created_at DESC LIMIT ?")
    args.append(max(1, min(int(limit), 100)))
    out = []
    for r in conn.execute(" ".join(sql), args).fetchall():
        d = dict(r)
        d["payload"] = _loads(d.get("payload"), {})
        out.append(d)
    return out


# ===========================================================================
# 教学经验（S3 蒸馏，这里只留读写）
# ===========================================================================

def add_experience(conn: sqlite3.Connection, *, scope: str, course_id: str = "",
                   kp: str = "", situation: str = "", strategy: str = "",
                   outcome_delta: float = 0.0, evidence_count: int = 1,
                   source_qa_id: str = "") -> str:
    eid = _new_id("ex")
    conn.execute(
        "INSERT INTO pedagogy_experiences(id, scope, course_id, kp, situation,"
        " strategy, outcome_delta, evidence_count, source_qa_id, created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?)",
        (eid, scope, course_id, kp, situation, strategy, float(outcome_delta),
         int(evidence_count), source_qa_id, _now()),
    )
    return eid


def upsert_experience(conn: sqlite3.Connection, *, scope: str, course_id: str = "",
                      kp: str = "", situation: str = "", strategy: str = "",
                      outcome_delta: float = 0.0, evidence_count: int = 1,
                      source_qa_id: str = "") -> dict:
    """同 (scope, kp, situation, strategy) 只留一条：累加证据、滑动平均效果。

    为什么是 upsert 而不是每次 insert：同一类困境会被反复遇到，
    堆一百条一样的经验只会把检索结果稀释成噪声。
    """
    row = conn.execute(
        "SELECT id, outcome_delta, evidence_count FROM pedagogy_experiences"
        " WHERE scope=? AND COALESCE(kp,'')=? AND situation=? AND strategy=?",
        (scope, kp, situation, strategy),
    ).fetchone()
    if row is None:
        eid = add_experience(conn, scope=scope, course_id=course_id, kp=kp,
                             situation=situation, strategy=strategy,
                             outcome_delta=outcome_delta,
                             evidence_count=evidence_count, source_qa_id=source_qa_id)
        return {"id": eid, "scope": scope, "kp": kp, "situation": situation,
                "strategy": strategy, "outcome_delta": outcome_delta,
                "evidence_count": evidence_count, "created": True}

    n = int(row["evidence_count"] or 1)
    # 滑动平均：新证据占 1/(n+1) 权重
    delta = (float(row["outcome_delta"] or 0) * n + outcome_delta) / (n + 1)
    conn.execute(
        "UPDATE pedagogy_experiences SET outcome_delta=?, evidence_count=?,"
        " source_qa_id=? WHERE id=?",
        (round(delta, 4), n + 1, source_qa_id or "", row["id"]),
    )
    return {"id": row["id"], "scope": scope, "kp": kp, "situation": situation,
            "strategy": strategy, "outcome_delta": round(delta, 4),
            "evidence_count": n + 1, "created": False}


def list_experiences(conn: sqlite3.Connection, *, kp: str = "", limit: int = 3) -> list[dict]:
    sql = ["SELECT * FROM pedagogy_experiences WHERE 1=1"]
    args: list[Any] = []
    if kp:
        sql.append("AND (kp=? OR scope='global')")
        args.append(kp)
    sql.append("ORDER BY outcome_delta DESC, evidence_count DESC LIMIT ?")
    args.append(max(1, min(int(limit), 20)))
    return [dict(r) for r in conn.execute(" ".join(sql), args).fetchall()]
