"""学情报告（A-06）。

铁律（§2.6）：**数字全部由 SQL + BKT 算，模型只负责把数字翻译成人话**，
而且必须引用这些数字。模型不可用 → `conclusion` 为空字符串，报告照常出。

为什么不让模型算：数字错一次，学生就再也不信这份报告了。
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import date, timedelta
from typing import Any

from backend.modules.teaching_flow.classroom.store import repo_assistant as ra

from . import analysis, prompts

log = logging.getLogger("classroom.agents.report")

#: 趋势图看几周
TREND_WEEKS = 4


def build_report(conn: sqlite3.Connection, *, profile_id: str, course_id: str,
                 today: date | None = None, llm: Any = None,
                 with_conclusion: bool = True) -> dict:
    """生成一份个人周报（不落库；落库由路由决定）。"""
    course = _course(conn, course_id)
    week = analysis.learning_week((course or {}).get("created_at") or "", today)

    study = _study(conn, profile_id, course_id, week["week_start"], week["week_end"])
    practice = _practice(conn, profile_id, week["week_start"], week["week_end"])
    weak = _weak_points(conn, profile_id, course_id)
    trend = _trend(conn, profile_id, (course or {}).get("created_at") or "", today)

    payload = {
        "period": week["period"],
        "week_range": f"{week['week_start']} ~ {week['week_end']}",
        "course_id": course_id,
        "study": study,
        "practice": practice,
        "weak_points": weak,
        "trend": trend,
        "conclusion": "",
    }

    if with_conclusion and llm is not None:
        payload["conclusion"] = _conclusion(payload, llm)
    return payload


async def build_report_async(conn: sqlite3.Connection, *, profile_id: str,
                             course_id: str, today: date | None = None,
                             llm: Any = None) -> dict:
    """同上，但结论段是异步生成的。"""
    payload = build_report(conn, profile_id=profile_id, course_id=course_id,
                           today=today, llm=None, with_conclusion=False)
    if llm is not None:
        payload["conclusion"] = await _conclusion_async(payload, llm)
    return payload


# ===========================================================================
# 各段（全部确定性）
# ===========================================================================

def _study(conn: sqlite3.Connection, profile_id: str, course_id: str,
           start: str, end: str) -> dict:
    """学习时长：只统计本课程单元上的会话。"""
    sql = ("SELECT COUNT(*) AS n, COALESCE(SUM(elapsed_sec),0) AS sec,"
           " COUNT(DISTINCT unit_id) AS units, COALESCE(SUM(qa_count),0) AS qa"
           " FROM sessions WHERE profile_id=? AND date(started_at) BETWEEN ? AND ?")
    args: list[Any] = [profile_id, start, end]
    if course_id:
        sql += " AND unit_id IN (SELECT id FROM units WHERE course_id=?)"
        args.append(course_id)
    row = conn.execute(sql, args).fetchone()
    return {"sessions": int(row["n"] or 0),
            "minutes": round(float(row["sec"] or 0) / 60.0, 1),
            "units_touched": int(row["units"] or 0),
            "qa_count": int(row["qa"] or 0)}


def _practice(conn: sqlite3.Connection, profile_id: str, start: str, end: str) -> dict:
    """练习：只算本时间段内的判分（不含 suspect）。"""
    rows = conn.execute(
        "SELECT verdict, score, max_score FROM submissions"
        " WHERE profile_id=? AND date(graded_at) BETWEEN ? AND ?",
        (profile_id, start, end),
    ).fetchall()
    counts = {"correct": 0, "partial": 0, "wrong": 0, "suspect": 0}
    got = total = 0.0
    for row in rows:
        verdict = str(row["verdict"] or "")
        counts[verdict] = counts.get(verdict, 0) + 1
        if verdict != "suspect":
            got += float(row["score"] or 0)
            total += float(row["max_score"] or 0)
    return {
        "questions": sum(v for k, v in counts.items() if k != "suspect"),
        "correct": counts["correct"], "partial": counts["partial"],
        "wrong": counts["wrong"], "suspect": counts["suspect"],
        "score_rate": round(got / total, 4) if total else 0.0,
        "assignments": _count_assignments(conn, profile_id, start, end),
    }


def _count_assignments(conn: sqlite3.Connection, profile_id: str,
                       start: str, end: str) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM assignments WHERE profile_id=?"
        " AND date(created_at) BETWEEN ? AND ?",
        (profile_id, start, end),
    ).fetchone()
    return int(row["n"] or 0)


def _weak_points(conn: sqlite3.Connection, profile_id: str, course_id: str) -> list[dict]:
    """取最弱的三块。

    **用 `compute_weak_points`（纯读回放），不读物化表** —— 物化表可能因为
    还没跑过重算而为空，那时报告会静默显示"没有薄弱点"，比报错更糟。
    """
    rows = analysis.compute_weak_points(conn, profile_id, course_id=course_id)
    return [{"kp": r["kp"], "name": r["name"], "p_mastery": r["p_mastery"],
             "level": r["level"], "attempts": r["attempts"]} for r in rows[:3]]


def _trend(conn: sqlite3.Connection, profile_id: str, created_at: str,
           today: date | None) -> list[dict]:
    """最近 N 周的得分率（只给有数据的周）。"""
    out: list[dict] = []
    for back in range(TREND_WEEKS - 1, -1, -1):
        day = (today or date.today()) - timedelta(days=7 * back)
        week = analysis.learning_week(created_at, day)
        rows = conn.execute(
            "SELECT score, max_score FROM submissions WHERE profile_id=?"
            " AND date(graded_at) BETWEEN ? AND ? AND verdict != 'suspect'",
            (profile_id, week["week_start"], week["week_end"]),
        ).fetchall()
        if not rows:
            continue
        got = sum(float(r["score"] or 0) for r in rows)
        total = sum(float(r["max_score"] or 0) for r in rows)
        out.append({"week": week["period"], "questions": len(rows),
                    "score_rate": round(got / total, 4) if total else 0.0})
    return out


# ===========================================================================
# 结论段（唯一用到模型的地方）
# ===========================================================================

def _facts(payload: dict) -> dict:
    """喂给模型的"事实块"—— 只有数字，没有解释。"""
    return {
        "本周学习": f"{payload['study']['minutes']} 分钟 / {payload['study']['sessions']} 次",
        "练习量": f"{payload['practice']['questions']} 题",
        "正确": payload["practice"]["correct"],
        "部分正确": payload["practice"]["partial"],
        "错误": payload["practice"]["wrong"],
        "得分率": f"{payload['practice']['score_rate']:.0%}",
        "最弱的点": [f"{w['name']}（掌握度 {w['p_mastery']:.2f}）"
                     for w in payload["weak_points"]],
        "最近几周": [f"{t['week']}: {t['score_rate']:.0%}" for t in payload["trend"]],
    }


def _conclusion(payload: dict, llm: Any) -> str:
    """同步版：模型不可用就返回空字符串（不阻塞报告）。"""
    return ""      # 生产走 `_conclusion_async`；同步路径不阻塞


async def _conclusion_async(payload: dict, llm: Any) -> str:
    try:
        text = await llm.chat(prompts.prompt_report_conclusion(facts=_facts(payload)),
                              max_tokens=220)
        return str(text or "").strip()
    except Exception as exc:                  # 没 key / 超时
        log.warning("报告结论生成失败：%s: %s", type(exc).__name__, exc)
        return ""


# ===========================================================================
# 落库
# ===========================================================================

def save_report(conn: sqlite3.Connection, *, profile_id: str, course_id: str,
                payload: dict) -> str:
    """同一 (档案, 课程, 周) 只留一份：已有就覆盖 payload，不新增行。"""
    existing = ra.find_report(conn, profile_id=profile_id, course_id=course_id,
                              period=payload["period"])
    start, _, end = str(payload.get("week_range") or " ~ ").partition(" ~ ")
    if existing:
        conn.execute(
            "UPDATE reports SET payload=?, week_start=?, week_end=? WHERE id=?",
            (ra._dumps(payload), start.strip(), end.strip(), existing["id"]),
        )
        return existing["id"]
    return ra.create_report(conn, scope="personal", profile_id=profile_id,
                            course_id=course_id, period=payload["period"],
                            week_start=start.strip(), week_end=end.strip(),
                            payload=payload)


# ===========================================================================
# 小工具
# ===========================================================================

def _course(conn: sqlite3.Connection, course_id: str) -> dict | None:
    from backend.modules.teaching_flow.classroom.store import repo

    return repo.get_course(conn, course_id) if course_id else None


def _nodes(conn: sqlite3.Connection, course_id: str) -> list[dict]:
    from . import kp_graph

    return kp_graph.nodes_of_course(conn, course_id)
