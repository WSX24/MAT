"""分析：错题本（A-04）/ 薄弱点（A-05）/ 溯源（Q-04）/ 学周（A-06 前置）。

三条纪律：

1. **数字不由 LLM 算。** 掌握概率走 BKT（确定性更新），
   LLM 只负责把数字翻译成人话（Explainable KT，见接口设计 §10.4）。
   依据：arXiv 2403.14661 —— 微调 LLM 约等于 BKT，不如专用 KT 模型。
2. **幂等。** `recompute_weak_points` 先删后写，跑一次和跑十次结果一样。
3. **只对语义 kp 建模。** 页号派生的 `P04-xxx-2` 不进 `weak_points`
   —— 否则 BKT 会给一次性标签建状态，永远学不出东西（§2.3）。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta
from typing import Any

from ._sql import transaction
from .kp_graph import is_semantic, prereq_chain

#: BKT-lite 参数。教育数据挖掘里的常用默认值，没有训练数据时用它起步。
BKT = {
    "p_init": 0.30,     # 初始掌握概率
    "p_learn": 0.15,    # 每次练习后"学会了"的转移概率
    "p_slip": 0.10,     # 会了却答错
    "p_guess": 0.20,    # 不会却答对
}

#: 掌握概率 → 三档（学生看到的是这个）
LEVEL_WEAK = 0.40
LEVEL_STRONG = 0.75

#: 判分结论 → 是否算"做对"（partial 不算掌握，但也不算全错）
_CORRECT_VERDICTS = {"correct"}


# ===========================================================================
# BKT（纯函数）
# ===========================================================================

def bkt_update(prior: float, correct: bool, *, params: dict | None = None) -> float:
    """一次观测后的掌握概率。**纯函数**：同样的输入永远同样的输出。

    `prior` 被夹在 [0.001, 0.999]，避免 0/1 让后续贝叶斯更新除零。
    """
    p = _clamp(prior)
    prm = {**BKT, **(params or {})}
    slip = float(prm["p_slip"])
    guess = float(prm["p_guess"])
    learn = float(prm["p_learn"])

    if correct:
        num = p * (1.0 - slip)
        den = num + (1.0 - p) * guess
    else:
        num = p * slip
        den = num + (1.0 - p) * (1.0 - guess)
    posterior = num / den if den else p

    # 学习转移：这次练习本身也可能让他"学会了"
    return _clamp(posterior + (1.0 - posterior) * learn)


def level_of(p_mastery: float) -> str:
    """掌握概率 → weak / normal / strong。"""
    p = _clamp(p_mastery)
    if p < LEVEL_WEAK:
        return "weak"
    if p < LEVEL_STRONG:
        return "normal"
    return "strong"


def ability_of(conn: sqlite3.Connection, profile_id: str) -> str:
    """学生水平（Q-02 分层讲解用）。

    优先用 `profiles.ability`（学生自己设过就以他为准）；
    否则按已建模 kp 的 `p_mastery` 均值推断；一个 kp 都没有 → basic（冷启动）。
    """
    row = conn.execute("SELECT ability FROM profiles WHERE id=?", (profile_id,)).fetchone()
    if row is not None and (row["ability"] or "").strip():
        return str(row["ability"]).strip()

    rows = conn.execute(
        "SELECT p_mastery FROM weak_points WHERE profile_id=?", (profile_id,)
    ).fetchall()
    values = [float(r["p_mastery"]) for r in rows if r["p_mastery"] is not None]
    if not values:
        return "basic"
    mean = sum(values) / len(values)
    if mean >= LEVEL_STRONG:
        return "advanced"
    if mean >= LEVEL_WEAK:
        return "medium"
    return "basic"


# ===========================================================================
# A-04 错题本
# ===========================================================================

def record_mistake(conn: sqlite3.Connection, profile_id: str, question: dict,
                   submission: dict) -> bool:
    """记一道错题。返回是否记录（只有 partial/wrong 才记）。

    做对了不删已有错题 —— 「已掌握」是学生的动作（`mark_mastered`），
    不是一次答对的自动结论。否则学生答对一次，错题本就把这条抹了，
    下次复习时看不到自己曾经错在哪。
    """
    verdict = str(submission.get("verdict") or "")
    if verdict not in ("partial", "wrong"):
        return False

    qid = str(question.get("id") or "")
    if not qid:
        return False
    kps = [k for k in _str_list(question.get("kp")) if is_semantic(k)]
    now = _now()

    with transaction(conn):
        row = conn.execute(
            "SELECT wrong_times, status FROM mistakes WHERE profile_id=? AND question_id=?",
            (profile_id, qid),
        ).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO mistakes(profile_id, question_id, unit_id, kp, wrong_times,"
                " evidence_count, last_wrong_at, status) VALUES(?,?,?,?,?,?,?,?)",
                (profile_id, qid, question.get("unit_id") or "", _dumps(kps),
                 1, 0, now, "open"),
            )
        else:
            # 曾经标成 mastered 的题又错了 → 回到 open（信念修正，见 §9.2 构件 3）
            conn.execute(
                "UPDATE mistakes SET wrong_times=wrong_times+1, last_wrong_at=?,"
                " evidence_count=0, status='open' WHERE profile_id=? AND question_id=?",
                (now, profile_id, qid),
            )
    return True


def mark_mastered(conn: sqlite3.Connection, profile_id: str, question_id: str,
                  *, evidence_count: int) -> None:
    """把错题标成已掌握（调用方必须先用 `evidence_sufficient` 校验过）。"""
    with transaction(conn):
        conn.execute(
            "UPDATE mistakes SET status='mastered', evidence_count=? "
            "WHERE profile_id=? AND question_id=?",
            (int(evidence_count), profile_id, question_id),
        )


def list_mistakes(conn: sqlite3.Connection, profile_id: str, *,
                  unit_id: str = "", kp: str = "", status: str = "") -> list[dict]:
    """错题本（按 kp 分组由调用方做，这里给平铺行 + 题目摘要）。"""
    sql = ["SELECT m.*, q.type, q.stem, q.difficulty, q.score AS max_score,"
           " q.quality_flag FROM mistakes m LEFT JOIN questions q ON q.id=m.question_id"
           " WHERE m.profile_id=?"]
    args: list[Any] = [profile_id]
    if unit_id:
        sql.append("AND m.unit_id=?")
        args.append(unit_id)
    if status:
        sql.append("AND m.status=?")
        args.append(status)
    sql.append("ORDER BY m.last_wrong_at DESC")
    rows = conn.execute(" ".join(sql), args).fetchall()
    out = [dict(r) for r in rows]
    if kp:
        out = [r for r in out if kp in _str_list(r.get("kp"))]
    for r in out:
        r["kp"] = _str_list(r.get("kp"))
    return out


# ===========================================================================
# A-05 薄弱点（幂等重算）
# ===========================================================================

def replay(conn: sqlite3.Connection, profile_id: str, *,
           course_id: str = "") -> dict[str, dict]:
    """全量回放作答 → 每个语义 kp 的 BKT 状态。**纯读，不写库。**

    拆出来是为了让"报告"能拿到**总是正确**的数字：
    物化表 `weak_points` 可能因为没跑过重算而为空，此时报告若直接读表
    就会静默显示"没有薄弱点" —— 那是假数据，比报错更糟。
    """
    rows = conn.execute(
        "SELECT s.question_id, s.verdict, s.graded_at, q.kp AS q_kp"
        " FROM submissions s LEFT JOIN questions q ON q.id=s.question_id"
        " WHERE s.profile_id=? ORDER BY s.graded_at, s.id",
        (profile_id,),
    ).fetchall()

    state: dict[str, dict] = {}
    for row in rows:
        verdict = str(row["verdict"] or "")
        if verdict == "suspect":
            continue                       # 存疑题不进统计（§3.3）
        kps = [k for k in _str_list(row["q_kp"]) if is_semantic(k)]
        if course_id:
            kps = [k for k in kps if _kp_in_course(conn, k, course_id)]
        for kp in kps:
            cur = state.setdefault(kp, {"p": BKT["p_init"], "attempts": 0,
                                        "wrong": 0, "correct": 0})
            correct = verdict in _CORRECT_VERDICTS
            cur["p"] = bkt_update(cur["p"], correct)
            cur["attempts"] += 1
            cur["correct" if correct else "wrong"] += 1
    return state


def compute_weak_points(conn: sqlite3.Connection, profile_id: str, *,
                        course_id: str = "") -> list[dict]:
    """回放 + 排序，**不写库**。报告/答疑用它，保证数字永远是最新的。"""
    state = replay(conn, profile_id, course_id=course_id)
    names = _kp_names(conn, list(state))
    out = []
    for kp, cur in state.items():
        attempts = cur["attempts"]
        out.append({
            "kp": kp,
            "name": names.get(kp) or kp,
            "attempts": attempts,
            "wrong": cur["wrong"],
            "p_mastery": round(cur["p"], 4),
            "alpha": 1 + cur["correct"],
            "beta": 1 + cur["wrong"],
            "score_rate": round(1 - cur["wrong"] / attempts, 4) if attempts else 0.0,
            "level": level_of(cur["p"]),
        })
    return sorted(out, key=lambda r: r["p_mastery"])


def recompute_weak_points(conn: sqlite3.Connection, profile_id: str, *,
                          course_id: str = "") -> list[dict]:
    """回放 → BKT → 重写 `weak_points`。**幂等。**

    为什么全量回放而不是增量：增量一旦漏一次（进程崩溃、并发写），
    之后所有数字都偏；全量回放的正确性只取决于 `submissions` 本身。

    `partial` 当"没做对"处理（BKT 是二元的），但 `wrong` 计数里也算一次 ——
    学生看到的是"这题我拿了部分分"，掌握度仍然不足。
    """
    rows = compute_weak_points(conn, profile_id, course_id=course_id)
    now = _now()
    with transaction(conn):
        conn.execute("DELETE FROM weak_points WHERE profile_id=?", (profile_id,))
        for row in rows:
            conn.execute(
                "INSERT INTO weak_points(profile_id, kp, attempts, wrong, p_mastery,"
                " alpha, beta, score_rate, level, updated_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?)",
                (profile_id, row["kp"], row["attempts"], row["wrong"],
                 row["p_mastery"], row["alpha"], row["beta"],
                 row["score_rate"], row["level"], now),
            )
    return list_weak_points(conn, profile_id)


def list_weak_points(conn: sqlite3.Connection, profile_id: str, *,
                     level: str = "") -> list[dict]:
    sql = ["SELECT w.*, n.name FROM weak_points w LEFT JOIN kp_nodes n ON n.id=w.kp"
           " WHERE w.profile_id=?"]
    args: list[Any] = [profile_id]
    if level:
        sql.append("AND w.level=?")
        args.append(level)
    sql.append("ORDER BY w.p_mastery ASC")
    return [dict(r) for r in conn.execute(" ".join(sql), args).fetchall()]


# ===========================================================================
# Q-04 溯源
# ===========================================================================

def trace_root_cause(conn: sqlite3.Connection, profile_id: str, question_id: str,
                     *, depth: int = 3) -> dict:
    """这道题为什么错：沿前置链找「最早失守」的那一环。

    判据：链上 `attempts > 0` 且 `p_mastery` 最低的 kp。全都没练过 → 返回链首
    并标记 `cold_start=True`（说明是"没学过"而不是"学过但错了"）。
    """
    q = conn.execute("SELECT id, kp, unit_id FROM questions WHERE id=?", (question_id,)).fetchone()
    if q is None:
        return {"ok": False, "reason": "题目不存在"}

    own = [k for k in _str_list(q["kp"]) if is_semantic(k)]
    chain: list[str] = []
    for kp in own:
        for pre in prereq_chain(conn, kp, depth=depth):
            if pre not in chain:
                chain.append(pre)

    known = _mastery_map(conn, profile_id, chain + own)
    practiced = {k: v for k, v in known.items() if v["attempts"] > 0}

    if practiced:
        worst = min(practiced.items(), key=lambda kv: (kv[1]["p_mastery"], kv[1]["attempts"]))
        return {"ok": True, "kp_chain": chain, "root_cause": worst[0],
                "p_mastery": worst[1]["p_mastery"], "cold_start": False,
                "candidates": [{"kp": k, "p_mastery": v["p_mastery"], "attempts": v["attempts"]}
                               for k, v in practiced.items()]}

    head = chain[0] if chain else (own[0] if own else "")
    return {"ok": bool(head), "kp_chain": chain, "root_cause": head,
            "p_mastery": None, "cold_start": True, "candidates": []}


def _mastery_map(conn: sqlite3.Connection, profile_id: str,
                 kps: list[str]) -> dict[str, dict]:
    if not kps:
        return {}
    marks = ",".join("?" * len(kps))
    rows = conn.execute(
        f"SELECT kp, p_mastery, attempts FROM weak_points"
        f" WHERE profile_id=? AND kp IN ({marks})",
        [profile_id, *kps],
    ).fetchall()
    return {r["kp"]: {"p_mastery": float(r["p_mastery"] or 0.0),
                      "attempts": int(r["attempts"] or 0)} for r in rows}


# ===========================================================================
# 学周（A-06 的前置，纯函数）
# ===========================================================================

def learning_week(created_at: str, today: date | None = None) -> dict:
    """课程内相对周：从课程生成那天算起，每 7 天一周（接口设计 §2.6）。

    返回 `{n, period, week_start, week_end}`。
    `today < created`（时钟错乱）→ clamp 到第 1 周，不抛。
    """
    start_day = _as_date(created_at) or (today or date.today())
    cur = today or date.today()
    days = max(0, (cur - start_day).days)
    n = days // 7 + 1
    begin = start_day + timedelta(days=(n - 1) * 7)
    return {
        "n": n,
        "period": f"W{n:02d}",
        "week_start": begin.isoformat(),
        "week_end": (begin + timedelta(days=6)).isoformat(),
    }


def iso_week(today: date | None = None) -> str:
    """跨课程的整体报告用 ISO 周（`2026-W47`）。

    注意 ISO 的反直觉之处：2027-01-01 属于 `2026-W53`（第 1 周 = 含 1 月 4 日那周）。
    这是标准行为，不是 bug。
    """
    y, w, _ = (today or date.today()).isocalendar()
    return f"{y}-W{w:02d}"


# ===========================================================================
# 小工具
# ===========================================================================

def _clamp(p: float) -> float:
    try:
        v = float(p)
    except (TypeError, ValueError):
        return BKT["p_init"]
    return max(0.001, min(0.999, v))


def _kp_names(conn: sqlite3.Connection, kps: list[str]) -> dict[str, str]:
    if not kps:
        return {}
    marks = ",".join("?" * len(kps))
    rows = conn.execute(f"SELECT id, name FROM kp_nodes WHERE id IN ({marks})", kps)
    return {r["id"]: (r["name"] or r["id"]) for r in rows}


def _kp_in_course(conn: sqlite3.Connection, kp: str, course_id: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM kp_nodes WHERE id=? AND course_id=?", (kp, course_id)
    ).fetchone()
    return row is not None


def _as_date(value: Any) -> date | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            return None


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _str_list(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(x) for x in raw if str(x).strip()]
    if isinstance(raw, str) and raw.strip():
        try:
            val = json.loads(raw)
        except (TypeError, ValueError):
            return [raw]
        return [str(x) for x in val if str(x).strip()] if isinstance(val, list) else []
    return []
