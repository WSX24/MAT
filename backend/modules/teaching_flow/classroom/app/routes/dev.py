"""诊断接口（设计文档 §4「/dev」，`CLASSROOM_DEV=1` 才存在）。

默认关的时候**必须和"没有这个路由"一模一样**（404），不是 403、不是空数组：
"存在但没权限"本身就是一条信息，产品面不该有它。
"""

from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Depends

from backend.modules.teaching_flow.classroom.store import repo

from .. import deps
from ..errors import not_found

log = logging.getLogger("classroom.app")

router = APIRouter(prefix="/dev", tags=["dev"])


def require_dev() -> None:
    if not deps.dev_enabled():
        raise not_found("页面")


@router.get("/units/{unit_id}/plan", dependencies=[Depends(require_dev)])
def dev_plan(unit_id: str, conn=Depends(deps.get_conn)) -> dict:
    unit = repo.get_unit(conn, unit_id)
    if unit is None:
        raise not_found("这个单元")
    deck_id = deps.deck_id_of(unit)
    if not deck_id:
        raise not_found("这个单元的课件")
    try:
        from backend.modules.teaching_flow.classroom.deck.store import plan_json

        path = plan_json(deck_id)
    except Exception as e:
        raise not_found(f"这个单元的 plan.json（{e}）")
    if not path.is_file():
        raise not_found("plan.json（这个单元还没备课）")
    try:
        plan = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise not_found(f"读不出来的 plan.json（{e}）")
    return {"unit_id": unit_id, "deck_id": deck_id, "plan": plan}


@router.get("/sessions/{session_id}/events", dependencies=[Depends(require_dev)])
def dev_events(session_id: str, limit: int = 200, conn=Depends(deps.get_conn)) -> dict:
    if repo.get_session(conn, session_id) is None:
        raise not_found("这个会话")
    capped = max(1, min(int(limit or 200), repo.EVENTS_KEEP))
    return {
        "session_id": session_id,
        "count": repo.count_events(conn, session_id),
        "items": repo.list_events(conn, session_id, capped),
    }


# ===========================================================================
# 助教：轨迹 / 校验 / 经验（S3）
#
# 这三个面板存在的理由：**没有它们，Agent 与对话 LLM 在运维上无法区分**。
# 出问题时只能靠猜"它到底调了什么、为什么这么判"。
# ===========================================================================

@router.get("/agent-traces", dependencies=[Depends(require_dev)])
def dev_traces(profile_id: str = "", mode: str = "", limit: int = 50,
               conn=Depends(deps.get_conn)) -> dict:
    """决策轨迹：每步的 reason / tool / result / 是否回滚。"""
    from backend.modules.teaching_flow.classroom.store import repo_assistant as ra

    rows = ra.list_traces(conn, profile_id=profile_id, mode=mode,
                          limit=max(1, min(int(limit or 50), 200)))
    return {"count": len(rows), "items": rows}


@router.get("/verifier-runs", dependencies=[Depends(require_dev)])
def dev_verifier_runs(subject_id: str = "", limit: int = 50,
                      conn=Depends(deps.get_conn)) -> dict:
    """校验记录：哪些外部信号判过了、哪些判不过。"""
    from backend.modules.teaching_flow.classroom.store import repo_assistant as ra

    rows = ra.list_verifier_runs(conn, subject_id=subject_id,
                                 limit=max(1, min(int(limit or 50), 200)))
    return {"count": len(rows), "items": rows}


@router.get("/experiences", dependencies=[Depends(require_dev)])
def dev_experiences(kp: str = "", limit: int = 50,
                    conn=Depends(deps.get_conn)) -> dict:
    """教学经验库：观察蒸馏质量（是不是在攒有用的东西）。"""
    from backend.modules.teaching_flow.classroom.store import repo_assistant as ra

    rows = ra.list_experiences(conn, kp=kp, limit=max(1, min(int(limit or 50), 200)))
    return {"count": len(rows), "items": rows}


@router.post("/experiences/distill", dependencies=[Depends(require_dev)])
def dev_distill(limit: int = 20, conn=Depends(deps.get_conn)) -> dict:
    """手动触发蒸馏（S3 先手动，跑通再接自动）。

    自动化的时机与频率按接口设计 §13.1：攒够 20 条对话或每天一次，用便宜模型。
    """
    from backend.modules.teaching_flow.classroom.agents.assistant import experiences

    result = experiences.distill_pending(conn, limit=limit,
                                         llm=deps.llm_for_chat())
    conn.commit()
    log.info("蒸馏完成 distilled=%s skipped=%s", result["distilled"], result["skipped"])
    return result


@router.post("/units/{unit_id}/bootstrap-questions", dependencies=[Depends(require_dev)])
def dev_bootstrap_questions(unit_id: str, count: int = 6,
                            conn=Depends(deps.get_conn)) -> dict:
    """用 `DeckSource` 出占位题（**仅供联调**，质量故意很低）。

    教师 Agent 上线后这条路应该不再需要 —— 它是"没有出题能力时链路也能跑通"的兜底。
    """
    import asyncio

    from backend.modules.teaching_flow.classroom.agents.assistant import sources

    unit = repo.get_unit(conn, unit_id)
    if unit is None:
        raise not_found("这个单元")
    source = sources.DeckSource().bind(conn)
    items = asyncio.run(source.generate(unit_id=unit_id, kp=[], types=["judge"],
                                        count=count, difficulty="easy"))
    if not items:
        return {"added": 0, "ids": [], "warnings": ["这个单元没有可用的 plan.json 内容"]}
    result = sources.persist(conn, items, unit_id=unit_id,
                             course_id=str(unit.get("course_id") or ""))
    conn.commit()
    log.info("占位题生成 unit=%s added=%s", unit_id, result["added"])
    return result
