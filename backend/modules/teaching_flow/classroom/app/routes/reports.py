"""学情报告（助教文档 §2.6 / §3.4）。

**数字全部确定性计算，模型只写结论段**，且不可用时结论为空、报告照出。

周的口径是「课程内相对周」：从 `courses.created_at` 算起，每 7 天一周。
不是自然周 —— 单人自学没有班级可对齐，自然周会冒出"休假两周"的空白周。
"""

from __future__ import annotations

import logging
from datetime import date

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from backend.modules.teaching_flow.classroom.store import repo, repo_assistant as ra

from .. import deps
from ..errors import bad_request, not_found

log = logging.getLogger("classroom.app")

router = APIRouter(prefix="/api/v1", tags=["reports"])


class ReportIn(BaseModel):
    course_id: str = ""
    profile_id: str = ""
    #: 可选：按某个日期算"第几周"（测试/补历史用）
    today: str = ""


@router.post("/reports")
async def create_report(body: ReportIn, conn=Depends(deps.get_conn)) -> dict:
    """生成（或刷新）本周报告。

    同一 (档案, 课程, 周) 只留一份 —— 重复点"生成"不会堆出一堆同名报告。
    """
    from backend.modules.teaching_flow.classroom.agents.assistant import report

    pid = (body.profile_id or "").strip() or repo.active_profile_id(conn)
    if not pid or repo.get_profile(conn, pid) is None:
        raise not_found("这个档案")
    course_id = (body.course_id or "").strip()
    if not course_id:
        raise bad_request("要指定 course_id")
    if repo.get_course(conn, course_id) is None:
        raise not_found("这门课")

    today = _parse_date(body.today)
    payload = await report.build_report_async(conn, profile_id=pid, course_id=course_id,
                                             today=today, llm=deps.llm_for_chat())
    rid = report.save_report(conn, profile_id=pid, course_id=course_id, payload=payload)
    conn.commit()
    log.info("生成学情报告 id=%s period=%s practice=%s", rid,
             payload["period"], payload["practice"]["questions"])
    return {"id": rid, "period": payload["period"], "payload": payload}


@router.get("/reports")
def list_reports(course_id: str = "", profile_id: str = "",
                 conn=Depends(deps.get_conn)) -> dict:
    pid = (profile_id or "").strip() or repo.active_profile_id(conn)
    rows = ra.list_reports(conn, profile_id=pid, course_id=course_id)
    return {"items": [{"id": r["id"], "period": r["period"], "course_id": r["course_id"],
                       "week_start": r["week_start"], "week_end": r["week_end"],
                       "created_at": r["created_at"]} for r in rows],
            "total": len(rows)}


@router.get("/reports/{report_id}")
def get_report(report_id: str, conn=Depends(deps.get_conn)) -> dict:
    row = ra.get_report(conn, report_id)
    if row is None:
        raise not_found("这份报告")
    return row


@router.get("/profiles/{profile_id}/week")
def current_week(profile_id: str, course_id: str = "",
                 conn=Depends(deps.get_conn)) -> dict:
    """当前是第几周（前端显示"第 3 周（11/02 ~ 11/08）"用）。

    不需要生成报告就能看 —— 学生进学情页时先调这个。
    """
    from backend.modules.teaching_flow.classroom.agents.assistant import analysis

    if repo.get_profile(conn, profile_id) is None:
        raise not_found("这个档案")
    course = repo.get_course(conn, course_id) if course_id else None
    week = analysis.learning_week((course or {}).get("created_at") or "", date.today())
    return {"profile_id": profile_id, "course_id": course_id, **week,
            "iso_week": analysis.iso_week()}


def _parse_date(raw: str) -> date | None:
    text = (raw or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None
