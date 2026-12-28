"""答疑（Q-01 / Q-02 / Q-03 / Q-06 / Q-05）。

一条请求的完整路径：

    读学生状态 → 选策略（在枚举里，不是自由发挥）
      → 拼上下文（课件依据 + 引用 + 以往经验 + 最近几轮）
      → 生成
      → **leak_guard 硬检查**（不是提示词，是确定性拦截）
      → 落 qa_turns 两条

`ask()` 是**同步编排 + 一次模型调用**；需要多步工具循环的（溯源、推题）
走 `agent.AssistantAgent`（§9.6）。
"""

from __future__ import annotations

import json
import logging
import sqlite3
from typing import Any

from backend.modules.teaching_flow.classroom.store import repo_assistant as ra

from . import experiences as exp
from . import prompts, strategies
from .grading import normalize
from .verifiers import no_answer_leak

log = logging.getLogger("classroom.agents.qa")

#: 一次答疑最多带几轮历史（Q-06 多轮追问的上下文）
RECENT_TURNS = 6

#: 泄漏被拦下时的兜底话术（重写也失败时用）
_FALLBACK = "这一步先别急着看答案 —— 你先说说，你觉得关键要算什么？"


def student_state(conn: sqlite3.Connection, profile_id: str, *,
                  question_id: str = "", kp: str = "") -> dict:
    """答疑要用到的学生状态（确定性，不调模型）。

    给 `strategies.allowed_strategies` 和 prompt 用。
    """
    from . import analysis

    state: dict[str, Any] = {
        "ability": analysis.ability_of(conn, profile_id),
        "attempts": 0,
        "wrong_streak": 0,
        "asked_for_answer": False,
        "negative_emotion": False,
        "kp": kp,
    }
    if question_id:
        rows = conn.execute(
            "SELECT verdict FROM submissions WHERE profile_id=? AND question_id=?"
            " ORDER BY graded_at DESC LIMIT 5",
            (profile_id, question_id),
        ).fetchall()
        state["attempts"] = len(rows)
        streak = 0
        for row in rows:
            if str(row["verdict"]) in ("wrong", "partial"):
                streak += 1
            else:
                break
        state["wrong_streak"] = streak

    if kp:
        row = conn.execute(
            "SELECT p_mastery, level FROM weak_points WHERE profile_id=? AND kp=?",
            (profile_id, kp),
        ).fetchone()
        if row is not None:
            state["p_mastery"] = float(row["p_mastery"] or 0.0)
            state["level"] = str(row["level"] or "")
    return state


def detect_emotion(text: str) -> bool:
    """粗判负面情绪。宁可漏判（当普通提问），也不要误判 —— 误判会让学生觉得被贴标签。"""
    cues = ("不会", "不懂", "太难", "烦", "崩溃", "放弃", "学不会", "我不行", "听不懂", "好难")
    return any(c in str(text or "") for c in cues)


def detect_ask_for_answer(text: str) -> bool:
    cues = ("答案是", "直接告诉", "给我答案", "答案是什么", "告诉我结果", "别问了")
    return any(c in str(text or "") for c in cues)


def citations_for(conn: sqlite3.Connection, *, unit_row: dict | None,
                  kp: str = "", limit: int = 3) -> list[dict]:
    """从 `plan.json` 里找可以引用的原文（学生能点回课件那一页）。

    找不到就返回空 —— **不编造引用**。没有引用比假引用好。
    """
    if not unit_row:
        return []
    from .kp_graph import _load_plan

    plan = _load_plan(unit_row, None)
    if not plan:
        return []
    out: list[dict] = []
    for unit in plan.get("units") or []:
        kps = [str(k) for k in (unit.get("kp") or [])]
        if kp and kp not in kps:
            continue
        anchors = unit.get("anchors") or []
        out.append({
            "slide": unit.get("slide"),
            "anchor": anchors[0] if anchors else "",
            "quote": str(unit.get("summary") or unit.get("text") or "")[:120],
        })
        if len(out) >= limit:
            break
    return out


def context_for(conn: sqlite3.Connection, *, unit_row: dict | None, kp: str = "",
                limit: int = 6) -> str:
    """课件依据（拼成一段话给 prompt）。"""
    if not unit_row:
        return ""
    from .kp_graph import _load_plan

    plan = _load_plan(unit_row, None)
    if not plan:
        return ""
    lines: list[str] = []
    for unit in plan.get("units") or []:
        kps = [str(k) for k in (unit.get("kp") or [])]
        if kp and kp not in kps:
            continue
        summary = str(unit.get("summary") or "").strip()
        text = str(unit.get("text") or "").strip()
        if summary or text:
            lines.append(f"第{unit.get('slide')}页：{summary or text[:100]}")
        if len(lines) >= limit:
            break
    return "\n".join(lines)


async def ask(conn: sqlite3.Connection, qa_id: str, text: str, *, llm: Any,
              level: str = "", want_cot: bool = False,
              question_id: str = "", strategy: str = "") -> dict:
    """一次答疑。返回 `{turn_id, strategy_used, answer, reasoning, citations,
    refs, leak_guard, degraded}`。

    `llm` 可以是 `llm.LLM`，也可以是测试用的 `ScriptedLLM`
    —— 只要它有 `async chat(messages, json_mode=...) -> str`。
    """
    session = ra.get_qa_session(conn, qa_id)
    if session is None:
        return {"error": "not_found"}

    profile_id = session["profile_id"]
    unit_id = (session.get("unit_id") or "").strip()
    unit_row = ra_unit(conn, unit_id)
    level = (level or session.get("level") or "basic").strip() or "basic"

    question = ra.get_question(conn, question_id) if question_id else None
    kp = (question or {}).get("kp") or []
    kp0 = kp[0] if kp else ""

    state = student_state(conn, profile_id, question_id=question_id, kp=kp0)
    state["asked_for_answer"] = detect_ask_for_answer(text)
    state["negative_emotion"] = detect_emotion(text)

    chosen = strategies.pick_strategy(state, requested=strategy)
    ctx = context_for(conn, unit_row=unit_row, kp=kp0)
    # 把「这道题是什么、上次错在哪」拼进上下文。
    # 不这么做的话，学生说"这题为什么错"，模型只能反问"哪一道" ——
    # 我们明明知道是哪一道（`question_id` 就在手上）。
    q_block = question_block(conn, profile_id, question)
    if q_block:
        ctx = f"{q_block}\n{ctx}" if ctx else q_block
    cites = citations_for(conn, unit_row=unit_row, kp=kp0)
    recent = ra.recent_turns(conn, qa_id, limit=RECENT_TURNS)
    experiences = exp.retrieve(conn, kp=kp0) if kp0 else []

    degraded = False
    reasoning = ""
    try:
        if want_cot:
            raw = await llm.chat(
                prompts.prompt_cot(question=text, context=ctx, level=level),
                json_mode=True, max_tokens=800)
            answer, reasoning = _split_cot(raw)
        else:
            answer = await llm.chat(
                prompts.prompt_answer(question=text, level=level, strategy=chosen,
                                      context=ctx, citations=cites,
                                      recent=recent, experiences=experiences),
                max_tokens=600)
    except Exception as exc:                      # 没 key / 超时 / 服务商挂
        log.warning("答疑降级 qa=%s err=%s: %s", qa_id, type(exc).__name__, exc)
        degraded = True
        answer = _degrade_answer(ctx, cites)
        reasoning = ""

    # ---- leak_guard：硬规则，不是提示词 ----
    guard = _guard(answer, strategy=chosen, question=question)
    if not guard["blocked"]:
        pass
    else:
        answer, guard2 = await _rewrite_without_leak(
            answer, strategy=chosen, question=question, llm=llm)
        guard = {**guard, **guard2}

    ra.add_turn(conn, qa_id, role="student", text=text, kind="answer")
    turn_id = ra.add_turn(conn, qa_id, role="assistant", text=answer,
                          reasoning=reasoning, strategy=chosen, citations=cites,
                          leak_guard=guard, refs={}, kind="answer")
    ra.touch_qa_session(conn, qa_id, level=level)

    return {
        "turn_id": turn_id,
        "strategy_used": chosen,
        "answer": answer,
        "reasoning": reasoning,
        "citations": cites,
        "refs": {},
        "leak_guard": guard,
        "degraded": degraded,
    }


def question_block(conn: sqlite3.Connection, profile_id: str,
                   question: dict | None) -> str:
    """这道题 + 上次判分明细（给 prompt 用）。

    学生问"这题为什么错"时，模型必须知道"这题"是哪道、他上次错在哪，
    否则只能反问 —— 而那是产品层面的失败，不是模型的问题。
    """
    if not question:
        return ""
    lines = [f"这道题（{question.get('type')}）：{question.get('stem') or ''}"]
    sub = ra.list_submissions(conn, profile_id=profile_id,
                              question_id=question.get("id") or "", limit=1)
    if not sub:
        lines.append("他还没做过这道题。")
        return "\n".join(lines)

    last = sub[0]
    lines.append(f"他上次作答：{last.get('answer') or '（空）'}")
    lines.append(f"判分：{last.get('score')}/{last.get('max_score')}"
                 f"（{last.get('verdict')}）")
    missed = [p.get("text") for p in (last.get("point_hits") or [])
              if not p.get("hit") and p.get("text")]
    if missed:
        lines.append("没拿到的要点：" + "；".join(missed[:3]))
    bad_steps = [s.get("step_id") for s in (last.get("step_align") or [])
                 if s.get("status") != "ok"]
    if bad_steps:
        lines.append("没做对的步骤：" + "、".join(str(s) for s in bad_steps[:4]))
    return "\n".join(lines)


def _guard(answer: str, *, strategy: str, question: dict | None) -> dict:
    if not question:
        return {"blocked": False, "reason": "", "rewritten": False}
    check = no_answer_leak({"strategy": strategy, "text": answer},
                           {"question": question, "strategy": strategy})
    return {"blocked": not check["ok"],
            "reason": check["why"] if not check["ok"] else "",
            "rewritten": False}


async def _rewrite_without_leak(answer: str, *, strategy: str, question: dict | None,
                                llm: Any) -> tuple[str, dict]:
    """被拦下后重写一次。再泄漏就用兜底话术 —— 绝不放行。"""
    if question is None:
        return answer, {"blocked": False, "reason": "", "rewritten": False}
    try:
        rewritten = await llm.chat(
            prompts.prompt_leak_rewrite(answer=answer, strategy=strategy), max_tokens=500)
    except Exception:
        return _FALLBACK, {"blocked": True, "reason": "重写失败，已用兜底话术",
                           "rewritten": False}
    again = no_answer_leak({"strategy": strategy, "text": rewritten},
                           {"question": question, "strategy": strategy})
    if again["ok"]:
        return rewritten, {"blocked": True, "reason": "已改写", "rewritten": True}
    return _FALLBACK, {"blocked": True, "reason": "改写后仍泄漏，已用兜底话术",
                       "rewritten": False}


def _split_cot(raw: str) -> tuple[str, str]:
    """拆 CoT 的两段。解析失败就整段当答案，不抛。"""
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return (str(data.get("answer") or "").strip(),
                    str(data.get("reasoning") or "").strip())
    except (TypeError, ValueError):
        pass
    return str(raw or "").strip(), ""


def _degrade_answer(ctx: str, cites: list[dict]) -> str:
    """无模型时的降级回答：直接给课件原文，并说清楚"现在只有这个"。"""
    if cites:
        first = cites[0]
        return (f"现在只能给你课件原文：第{first.get('slide')}页 —— {first.get('quote', '')}"
                f"\n（讲解服务暂时不可用，稍后再问一次可能会有更细的解释。）")
    if ctx:
        return f"现在只能给你课件里的相关内容：{ctx[:200]}"
    return "讲解服务暂时不可用，这节课的课件里也没有能直接对应的内容。稍后再试一次。"


def ra_unit(conn: sqlite3.Connection, unit_id: str) -> dict | None:
    """取单元行（用主 repo —— 单元是课堂主线的表）。"""
    from backend.modules.teaching_flow.classroom.store import repo

    return repo.get_unit(conn, unit_id) if unit_id else None


# ===========================================================================
# Q-05 同类题
# ===========================================================================

def similar_questions(conn: sqlite3.Connection, *, question_id: str = "",
                      unit_id: str = "", kp: str = "", qtype: str = "",
                      limit: int = 3) -> list[dict]:
    """同 kp + 同题型优先，不够再退到同 kp、再退到同单元。

    排除存疑题与自己做过的原题（要的是"同类"，不是"同一道"）。
    """
    base = ra.get_question(conn, question_id) if question_id else None
    if base:
        unit_id = unit_id or base.get("unit_id") or ""
        qtype = qtype or base.get("type") or ""
        kps = base.get("kp") or []
        kp = kp or (kps[0] if kps else "")

    exclude = [question_id] if question_id else []
    out = ra.search_questions(conn, kp=kp, qtype=qtype, unit_id=unit_id,
                              exclude=exclude, limit=limit)
    if len(out) < limit and kp:
        more = ra.search_questions(conn, kp=kp, unit_id=unit_id,
                                   exclude=exclude + [q["id"] for q in out],
                                   limit=limit - len(out))
        out.extend(more)
    if len(out) < limit:
        more = ra.search_questions(conn, unit_id=unit_id,
                                   exclude=exclude + [q["id"] for q in out],
                                   limit=limit - len(out))
        out.extend(more)
    return out


def public_questions(questions: list[dict]) -> list[dict]:
    return [ra.public_view(q) for q in questions]


# ===========================================================================
# 可解释性：为什么这么判
# ===========================================================================

def explain_verdict(conn: sqlite3.Connection, submission_id: str) -> dict:
    """把一次判分的依据摊开给学生看（"为什么给我这个分"）。

    学生要能问出这句话并且得到答案 —— 否则判分就是个黑箱。
    """
    sub = ra.get_submission(conn, submission_id)
    if sub is None:
        return {"ok": False, "reason": "找不到这条作答"}
    question = ra.get_question(conn, sub["question_id"]) or {}
    return {
        "ok": True,
        "verdict": sub["verdict"],
        "score": sub["score"],
        "max_score": sub["max_score"],
        "points": sub.get("point_hits") or [],
        "steps": sub.get("step_align") or [],
        "verifier": sub.get("verifier") or [],
        "answer_reference": question.get("answer") or question.get("answer_key") or "",
        "degraded": bool(sub.get("degraded")),
    }


def _norm(text: str) -> str:
    return normalize(text)
