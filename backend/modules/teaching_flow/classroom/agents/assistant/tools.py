"""助教 Agent 的工具面（§8.4）。

权限靠工具面隔离，不靠提示词 —— 沿用《双脑三体方案设计》§0.4 铁律 3。

| 助教有 | 助教**没有** |
|---|---|
| 判分 / 落错题 / 推题 / 标掌握 | `write_questions`（出题是教师侧） |
| `flag_question_quality`（**只能标可疑**） | `update_question` / `delete_question` |

`flag_question_quality` 写的是 `quality_flag` 字段，不是题目内容 ——
助教能"举报"题，不能"改题"。

**写工具不自己 commit**：由 `agent.run()` 包在事务里，verify 失败要能整体回滚。
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class Tool:
    name: str
    fn: Callable[..., dict]
    desc: str
    args: str = ""
    writes: bool = False
    #: verify 失败时是否回滚（写工具默认 True）
    rollback: bool = True
    #: 用哪组 verifier 校验结果（空 = 不校验）
    verify: tuple[str, ...] = field(default_factory=tuple)


# ===========================================================================
# 读工具
# ===========================================================================

def _get_student_state(ctx: dict, **_: Any) -> dict:
    """学生画像：薄弱点、能力、最近表现。一句话能读懂的那种。"""
    from . import analysis

    conn, pid = ctx["conn"], ctx["profile_id"]
    weak = analysis.list_weak_points(conn, pid)[:3]
    ability = analysis.ability_of(conn, pid)
    mistakes = conn.execute(
        "SELECT COUNT(*) AS n FROM mistakes WHERE profile_id=? AND status='open'", (pid,)
    ).fetchone()["n"]
    digest = f"能力水平={ability}；未解决错题={int(mistakes or 0)}"
    if weak:
        digest += "；最弱的三块：" + "、".join(
            f"{w.get('name') or w['kp']}({w['p_mastery']:.2f})" for w in weak)
    return {"digest": digest, "ability": ability, "weak": weak,
            "open_mistakes": int(mistakes or 0)}


def _get_submission_detail(ctx: dict, question_id: str = "", **_: Any) -> dict:
    """某题最近一次作答的判分明细。"""
    from backend.modules.teaching_flow.classroom.store import repo_assistant as ra

    conn, pid = ctx["conn"], ctx["profile_id"]
    rows = ra.list_submissions(conn, profile_id=pid, question_id=question_id, limit=1)
    if not rows:
        return {"found": False, "digest": "这道题还没作答过"}
    sub = rows[0]
    return {"found": True, "verdict": sub["verdict"], "score": sub["score"],
            "points": sub.get("point_hits") or [],
            "steps": sub.get("step_align") or [],
            "digest": f"上次判分 {sub['score']}/{sub['max_score']}（{sub['verdict']}）"}


def _search_questions(ctx: dict, kp: str = "", qtype: str = "", limit: int = 3,
                      **_: Any) -> dict:
    from backend.modules.teaching_flow.classroom.store import repo_assistant as ra

    rows = ra.search_questions(ctx["conn"], kp=kp, qtype=qtype,
                               unit_id=ctx.get("unit_id") or "", limit=int(limit))
    return {"count": len(rows), "ids": [r["id"] for r in rows],
            "digest": f"找到 {len(rows)} 道同知识点题" if rows else "没找到同类题"}


def _prereq_chain(ctx: dict, kp: str = "", depth: int = 3, **_: Any) -> dict:
    from . import kp_graph

    chain = kp_graph.prereq_chain(ctx["conn"], kp, depth=int(depth))
    return {"chain": chain,
            "digest": ("前置：" + " → ".join(chain)) if chain else "这个概念没有记录前置"}


def _read_unit_content(ctx: dict, kp: str = "", **_: Any) -> dict:
    from . import qa

    text = qa.context_for(ctx["conn"], unit_row=qa.ra_unit(ctx["conn"],
                                                           ctx.get("unit_id") or ""),
                          kp=kp)
    return {"text": text, "digest": text[:120] or "课件里没有对应内容"}


def _retrieve_experience(ctx: dict, kp: str = "", **_: Any) -> dict:
    from . import experiences

    rows = experiences.retrieve(ctx["conn"], kp=kp)
    return {"count": len(rows), "items": rows,
            "digest": f"有 {len(rows)} 条相关经验" if rows else "还没有相关经验"}


# ===========================================================================
# 写工具（会改变环境 —— 这是 Agent 的硬标志）
# ===========================================================================

def _grade_answer(ctx: dict, question_id: str = "", answer: str = "", **_: Any) -> dict:
    """判一道题（不建作业，只判）。"""
    from backend.modules.teaching_flow.classroom.store import repo_assistant as ra
    from . import grading

    conn = ctx["conn"]
    q = ra.get_question(conn, question_id)
    if q is None:
        return {"ok": False, "why": "题目不存在"}
    result = grading.grade_question(q, answer)
    ra.insert_submission(conn, assignment_id=ctx.get("assignment_id") or "",
                         profile_id=ctx["profile_id"], question_id=question_id,
                         answer=answer, result=result)
    return {"ok": True, "result": result,
            "digest": f"判分 {result.get('score')}/{result.get('max_score')}"
                      f"（{result.get('verdict')}）"}


def _record_mistake(ctx: dict, question_id: str = "", **_: Any) -> dict:
    from backend.modules.teaching_flow.classroom.store import repo_assistant as ra
    from . import analysis

    conn = ctx["conn"]
    q = ra.get_question(conn, question_id)
    if q is None:
        return {"ok": False, "why": "题目不存在"}
    rows = ra.list_submissions(conn, profile_id=ctx["profile_id"],
                              question_id=question_id, limit=1)
    if not rows:
        return {"ok": False, "why": "没有可依据的作答"}
    ok = analysis.record_mistake(conn, ctx["profile_id"], q, rows[0])
    return {"ok": ok, "digest": "已记入错题本" if ok else "这次不用记错题"}


def _assign_practice(ctx: dict, kp: str = "", count: int = 3, **_: Any) -> dict:
    """推一组同类题（建一条作业）。"""
    from backend.modules.teaching_flow.classroom.store import repo_assistant as ra

    conn = ctx["conn"]
    rows = ra.search_questions(conn, kp=kp, unit_id=ctx.get("unit_id") or "",
                               limit=max(1, int(count)))
    if not rows:
        return {"ok": False, "why": "没有可推的同类题"}
    row = ra.create_assignment(conn, profile_id=ctx["profile_id"],
                               unit_id=ctx.get("unit_id") or "",
                               question_ids=[r["id"] for r in rows],
                               title=f"{kp} 巩固练习" if kp else "巩固练习")
    return {"ok": True, "assignment_id": row.get("id"), "count": len(rows),
            "digest": f"建了一条 {len(rows)} 道题的练习"}


def _mark_mastered(ctx: dict, question_id: str = "", **_: Any) -> dict:
    from backend.modules.teaching_flow.classroom.store import repo_assistant as ra
    from . import analysis

    conn = ctx["conn"]
    rows = ra.list_submissions(conn, profile_id=ctx["profile_id"],
                              question_id=question_id, limit=10)
    correct = sum(1 for r in rows if r.get("verdict") == "correct")
    if correct < 2:
        return {"ok": False, "why": f"证据不足：只有 {correct} 次做对"}
    analysis.mark_mastered(conn, ctx["profile_id"], question_id, evidence_count=correct)
    return {"ok": True, "digest": f"已标为掌握（{correct} 次做对）"}


def _flag_question_quality(ctx: dict, question_id: str = "", reason: str = "",
                           **_: Any) -> dict:
    """助教**唯一**能写题库的权限：标可疑，不能改题。"""
    from backend.modules.teaching_flow.classroom.store import repo_assistant as ra

    if not reason.strip():
        return {"ok": False, "why": "必须给理由"}
    ok = ra.set_quality(ctx["conn"], question_id, flag="suspect",
                        note=f"[助教] {reason.strip()}")
    return {"ok": ok, "digest": "已标记为存疑，等教师侧复核" if ok else "题目不存在"}


# ===========================================================================
# 注册表
# ===========================================================================

TOOLS: dict[str, Tool] = {
    # 读
    "get_student_state": Tool("get_student_state", _get_student_state,
                              "读学生画像：能力、薄弱点、未解决错题数"),
    "get_submission_detail": Tool("get_submission_detail", _get_submission_detail,
                                  "读某题最近一次判分明细", "question_id"),
    "search_questions": Tool("search_questions", _search_questions,
                             "按知识点检索可用题（已排除存疑题）", "kp, qtype, limit"),
    "prereq_chain": Tool("prereq_chain", _prereq_chain,
                         "沿概念图反向走前置知识点链", "kp, depth"),
    "read_unit_content": Tool("read_unit_content", _read_unit_content,
                              "读本单元课件里与知识点相关的内容", "kp"),
    "retrieve_experience": Tool("retrieve_experience", _retrieve_experience,
                                "检索以往类似困境的教学经验", "kp"),
    # 写（会改变环境）
    "grade_answer": Tool("grade_answer", _grade_answer, "判一道题并落库",
                         "question_id, answer", writes=True,
                         verify=("score_bounds",)),
    "record_mistake": Tool("record_mistake", _record_mistake, "把这道题记进错题本",
                           "question_id", writes=True,
                           verify=("verdict_not_correct",)),
    "assign_practice": Tool("assign_practice", _assign_practice, "推一组同类题（建作业）",
                            "kp, count", writes=True,
                            verify=("questions_available",)),
    "mark_mastered": Tool("mark_mastered", _mark_mastered, "把错题标为已掌握（需证据）",
                          "question_id", writes=True,
                          verify=("evidence_sufficient",)),
    "flag_question_quality": Tool("flag_question_quality", _flag_question_quality,
                                  "标记题目存疑（唯一能写题库的权限）",
                                  "question_id, reason", writes=True),
}

#: 各 mode 允许的工具子集（§9.5）
MODE_TOOLS: dict[str, tuple[str, ...]] = {
    "tutor": tuple(TOOLS),
    "grader": ("get_submission_detail", "read_unit_content", "grade_answer",
               "record_mistake", "flag_question_quality"),
}


def tools_for(mode: str) -> list[dict]:
    """给 prompt 用的工具描述（只列该 mode 允许的）。"""
    names = MODE_TOOLS.get(mode, MODE_TOOLS["tutor"])
    return [{"name": n, "desc": TOOLS[n].desc, "args": TOOLS[n].args,
             "writes": TOOLS[n].writes} for n in names if n in TOOLS]


def allowed(mode: str, name: str) -> bool:
    return name in MODE_TOOLS.get(mode, ())


def dispatch(ctx: dict, name: str, args: dict) -> dict:
    """执行一个工具。**不 commit** —— 由调用方（agent.run）包事务。"""
    tool = TOOLS.get(name)
    if tool is None:
        return {"ok": False, "why": f"没有这个工具：{name}"}
    if not allowed(ctx.get("mode") or "tutor", name):
        # 权限是结构性的：越权调用直接拒绝，不靠提示词约束
        return {"ok": False, "why": f"当前模式下不允许使用 {name}"}
    try:
        return tool.fn(ctx, **(args or {}))
    except TypeError as exc:
        return {"ok": False, "why": f"参数不对：{exc}"}
    except Exception as exc:
        return {"ok": False, "why": f"{type(exc).__name__}: {exc}"}


def digest(result: dict, limit: int = 120) -> str:
    """把工具结果压成一行，进 trace / prompt。"""
    text = str(result.get("digest") or result.get("why") or "")
    if not text:
        text = json.dumps(result, ensure_ascii=False, default=str)
    return text[:limit]
