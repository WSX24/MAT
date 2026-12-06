"""答疑（助教文档 §3.5）。

两条通道，刻意分开：

* `POST /qa/sessions/{id}/ask` —— **一次模型调用**的直接答疑（Q-01/02/03/06）。
  快、便宜，绝大多数问题走这里。
* `POST /qa/sessions/{id}/diagnose` —— **Agent 循环**（Q-04 溯源 + 推题）。
  慢、贵，只在"这题我为什么错"这种需要查多处状态时才用。

`leak_guard` 是硬规则：输出前过确定性检查，不是靠提示词约束（§3.5）。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from backend.modules.teaching_flow.classroom.store import repo, repo_assistant as ra

from .. import deps
from ..errors import bad_request, not_found

log = logging.getLogger("classroom.app")

router = APIRouter(prefix="/api/v1", tags=["qa"])


class QaSessionIn(BaseModel):
    profile_id: str = ""
    unit_id: str = ""
    level: str = "basic"
    strategy_policy: str = "auto"


class AskIn(BaseModel):
    text: str = ""
    level: str = ""
    want_cot: bool = False
    question_id: str = ""
    strategy: str = ""


class StrategyIn(BaseModel):
    strategy: str = ""


class DiagnoseIn(BaseModel):
    question_id: str = ""
    text: str = ""


@router.get("/qa/strategies")
def list_strategies() -> dict:
    """策略枚举（前端"换个讲法"菜单用它）。"""
    from backend.modules.teaching_flow.classroom.agents.assistant import strategies

    return {"items": strategies.as_list()}


@router.post("/qa/sessions")
def create_session(body: QaSessionIn, conn=Depends(deps.get_conn)) -> dict:
    pid = (body.profile_id or "").strip() or repo.active_profile_id(conn)
    if not pid or repo.get_profile(conn, pid) is None:
        raise not_found("这个档案")
    if body.level not in ("basic", "medium", "advanced", ""):
        raise bad_request("level 只能是 basic / medium / advanced")

    from backend.modules.teaching_flow.classroom.agents.assistant import analysis

    level = body.level or analysis.ability_of(conn, pid)
    row = ra.create_qa_session(conn, profile_id=pid, unit_id=body.unit_id,
                               level=level, strategy_policy=body.strategy_policy)
    conn.commit()
    log.info("建答疑会话 qa=%s profile=%s level=%s", row.get("id"), pid, level)
    return {"qa_id": row["id"], "level": row["level"],
            "strategy_policy": row["strategy_policy"]}


@router.get("/qa/sessions/{qa_id}")
def get_session(qa_id: str, conn=Depends(deps.get_conn)) -> dict:
    row = ra.get_qa_session(conn, qa_id)
    if row is None:
        raise not_found("这个答疑会话")
    return {**row, "turns": ra.list_turns(conn, qa_id)}


@router.post("/qa/sessions/{qa_id}/strategy")
def set_strategy(qa_id: str, body: StrategyIn, conn=Depends(deps.get_conn)) -> dict:
    from backend.modules.teaching_flow.classroom.agents.assistant import strategies

    if body.strategy not in strategies.STRATEGIES:
        raise bad_request("没有这个策略")
    if ra.get_qa_session(conn, qa_id) is None:
        raise not_found("这个答疑会话")
    ra.touch_qa_session(conn, qa_id, strategy_policy=f"fixed:{body.strategy}")
    conn.commit()
    return {"strategy": body.strategy}


@router.post("/qa/sessions/{qa_id}/ask")
async def ask(qa_id: str, body: AskIn, conn=Depends(deps.get_conn)) -> dict:
    """一次答疑。没有 key 也返回 200 —— 降级成课件原文，`degraded=true`。"""
    from backend.modules.teaching_flow.classroom.agents.assistant import qa

    session = ra.get_qa_session(conn, qa_id)
    if session is None:
        raise not_found("这个答疑会话")
    text = (body.text or "").strip()
    if not text:
        raise bad_request("问题不能为空")

    result = await qa.ask(conn, qa_id, text, llm=deps.llm_for_chat(),
                          level=body.level, want_cot=body.want_cot,
                          question_id=body.question_id, strategy=_strategy(session, body))
    conn.commit()

    if result.get("error") == "not_found":
        raise not_found("这个答疑会话")
    log.info("答疑 qa=%s strategy=%s degraded=%s leak=%s", qa_id,
             result.get("strategy_used"), result.get("degraded"),
             (result.get("leak_guard") or {}).get("blocked"))
    return result


@router.post("/qa/sessions/{qa_id}/diagnose")
async def diagnose(qa_id: str, body: DiagnoseIn,
                   conn=Depends(deps.get_conn)) -> dict:
    """Agent 循环：查状态 → 溯源 → 找同类题 → 推题 → 讲解（Q-04 + Q-05）。"""
    from backend.modules.teaching_flow.classroom.agents.assistant import agent as agent_mod
    from backend.modules.teaching_flow.classroom.agents.assistant import qa

    session = ra.get_qa_session(conn, qa_id)
    if session is None:
        raise not_found("这个答疑会话")
    question_id = (body.question_id or "").strip()
    if question_id and ra.get_question(conn, question_id) is None:
        raise not_found("这道题")

    question = ra.get_question(conn, question_id) if question_id else {}
    kps = (question or {}).get("kp") or []
    goal = agent_mod.Goal(
        type="diagnose",
        text=(body.text or f"学生想弄明白：{question.get('stem') or '这道题'}").strip(),
        done_when="找到他卡在哪个知识点，并给出一个具体可做的下一步",
        question_id=question_id,
        kp=kps[0] if kps else "",
    )
    runner = agent_mod.AssistantAgent(
        llm=deps.llm_for_chat(), conn=conn,
        profile_id=session["profile_id"], mode="tutor",
        unit_id=session.get("unit_id") or "")
    outcome = await runner.run(goal)
    conn.commit()

    # 把结果也落成一轮对话，前端一次请求就能渲染
    ra.add_turn(conn, qa_id, role="student", text=goal.text)
    turn_id = ra.add_turn(conn, qa_id, role="assistant", text=outcome["answer"],
                          strategy="diagnose", refs={"trace_id": outcome["trace_id"],
                                                     "outcome": outcome["outcome"]},
                          kind="trace")
    conn.commit()

    log.info("溯源 qa=%s outcome=%s steps=%s", qa_id, outcome["outcome"],
             len(outcome["steps"]))
    return {**outcome, "turn_id": turn_id}


@router.get("/qa/sessions/{qa_id}/similar")
def similar(qa_id: str, question_id: str = "", limit: int = 3,
            conn=Depends(deps.get_conn)) -> dict:
    """同类题（Q-05）。"""
    from backend.modules.teaching_flow.classroom.agents.assistant import qa

    session = ra.get_qa_session(conn, qa_id)
    if session is None:
        raise not_found("这个答疑会话")
    rows = qa.similar_questions(conn, question_id=question_id,
                                unit_id=session.get("unit_id") or "", limit=limit)
    return {"items": qa.public_questions(rows), "total": len(rows)}


@router.get("/submissions/{submission_id}/explain")
def explain(submission_id: str, conn=Depends(deps.get_conn)) -> dict:
    """「为什么给我这个分」—— 学生有权问这个问题。"""
    from backend.modules.teaching_flow.classroom.agents.assistant import qa

    body = qa.explain_verdict(conn, submission_id)
    if not body.get("ok"):
        raise not_found("这条作答")
    return body


def _strategy(session: dict, body: AskIn) -> str:
    """请求指定 > 会话固定 > 空（交给 allowed_strategies 自动挑）。"""
    if body.strategy:
        return body.strategy
    policy = str(session.get("strategy_policy") or "auto")
    if policy.startswith("fixed:"):
        return policy.split(":", 1)[1]
    return ""
