"""题库（助教文档 §3.1）。

这一组接口的**唯一硬约束**：学生可见的响应里永不含 `answer` / `answer_key` /
`rubric` / `step_model`。判分依据只走 `/questions/{id}/rubric`（教师/教研用）。

`PATCH /questions/{id}/quality` 是助教**唯一**能写题库的字段 ——
只能标"这题可疑"，不能改题（改题是教师侧的事）。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from backend.modules.teaching_flow.classroom.store import repo, repo_assistant as ra

from .. import deps
from ..errors import ApiError, bad_request, not_found

log = logging.getLogger("classroom.app")

router = APIRouter(prefix="/api/v1", tags=["questions"])

_VALID_TYPES = {"choice", "fill", "judge", "short", "calc"}
_VALID_DIFFICULTY = {"easy", "medium", "hard"}


class QuestionIn(BaseModel):
    type: str = ""
    stem: str = ""
    options: list = Field(default_factory=list)
    answer: str = ""
    answer_key: str = ""
    intent: str = ""
    rubric: list = Field(default_factory=list)
    step_model: dict = Field(default_factory=dict)
    kp: list = Field(default_factory=list)
    difficulty: str = "medium"
    score: float = 0.0
    source: str = "imported"
    status: str = "available"


class ImportIn(BaseModel):
    unit_id: str = ""
    items: list[QuestionIn] = Field(default_factory=list)


class QualityIn(BaseModel):
    flag: str = "ok"
    note: str = ""


@router.get("/questions")
def list_questions(unit_id: str = "", kp: str = "", type: str = "",
                   quality: str = "", status: str = "available",
                   limit: int = 50, offset: int = 0,
                   conn=Depends(deps.get_conn)) -> dict:
    """题库列表。默认只给 `available`，学生侧调用方不用记得过滤。"""
    items = ra.list_questions(conn, unit_id=unit_id, kp=kp, qtype=type,
                              quality=quality, status=status,
                              limit=limit, offset=offset)
    total = ra.count_questions(conn, unit_id=unit_id, kp=kp, type=type,
                               status=status, quality=quality)
    return {"items": [ra.public_view(q) for q in items], "total": total,
            "limit": limit, "offset": offset}


@router.post("/questions/import")
def import_questions(body: ImportIn, conn=Depends(deps.get_conn)) -> dict:
    """导入题目（外部题库 / 手工 JSON）。

    `unit_id` 可以从 body 给，也可以每道题自带。导入时顺手补概念图节点，
    否则 `kp_exists` 校验会失败、错题本也挂不上知识点。
    """
    if not body.items:
        raise bad_request("没有要导入的题目")
    unit_id = (body.unit_id or "").strip()
    if unit_id:
        unit = repo.get_unit(conn, unit_id)
        if unit is None:
            raise not_found("这个单元")
    else:
        unit = {}

    ids: list[str] = []
    warnings: list[str] = []
    for item in body.items:
        data = item.model_dump()
        _validate(data)
        qtype = data["type"]
        # 结构性必填项：没有它们，这道题判不了分（§7.1 的 rubric_complete / step_model_valid）
        if qtype in ("short", "essay") and not data["rubric"]:
            raise bad_request("主观题必须带 rubric（要点表），否则无法判分")
        if qtype == "calc" and not data["step_model"]:
            raise bad_request("计算题必须带 step_model（步骤模型），否则无法判分")
        if qtype in ("choice", "judge", "fill") and not data["answer_key"]:
            raise bad_request(f"{qtype} 题必须带 answer_key")

        course_id = str((unit or {}).get("course_id") or "")
        qid = ra.insert_question(conn, data, unit_id=unit_id, course_id=course_id)
        ids.append(qid)

        from backend.modules.teaching_flow.classroom.agents.assistant import kp_graph

        for kp in data["kp"]:
            kp_graph.ensure_kp(conn, kp, course_id=course_id,
                               unit_id=unit_id or str(data.get("unit_id") or ""))
        if not data["kp"]:
            warnings.append(f"{qid} 没有 kp，判分后无法归错题本")

    conn.commit()
    log.info("导入题目 unit=%s added=%s warnings=%s", unit_id, len(ids), len(warnings))
    return {"added": len(ids), "ids": ids, "warnings": warnings}


@router.get("/questions/{question_id}/rubric")
def question_rubric(question_id: str, conn=Depends(deps.get_conn)) -> dict:
    """判分依据（要点表 / 步骤模型）。**不要暴露给学生端**。"""
    q = ra.get_question(conn, question_id)
    if q is None:
        raise not_found("这道题")
    return {"id": q["id"], "type": q["type"], "intent": q.get("intent", ""),
            "answer": q.get("answer", ""), "answer_key": q.get("answer_key", ""),
            "rubric": q.get("rubric") or [], "step_model": q.get("step_model") or {},
            "score": q.get("score")}


@router.patch("/questions/{question_id}/quality")
def patch_quality(question_id: str, body: QualityIn,
                  conn=Depends(deps.get_conn)) -> dict:
    """标记题目可疑（助教/学生唯一能写题库的字段）。"""
    if body.flag not in ("ok", "suspect"):
        raise bad_request("flag 只能是 ok 或 suspect")
    q = ra.get_question(conn, question_id)
    if q is None:
        raise not_found("这道题")
    ra.set_quality(conn, question_id, flag=body.flag, note=body.note.strip())
    conn.commit()
    log.info("题目质量标记 q=%s flag=%s", question_id, body.flag)
    return {"ok": True, "id": question_id, "quality_flag": body.flag}


@router.delete("/questions/{question_id}")
def delete_question(question_id: str, conn=Depends(deps.get_conn)) -> dict:
    """软删（`source='deleted'`）。硬删会让历史 submission 指空。"""
    if not ra.delete_question(conn, question_id):
        raise not_found("这道题")
    conn.commit()
    return {"ok": True, "id": question_id}


def _validate(data: dict) -> None:
    qtype = (data.get("type") or "").strip()
    if qtype not in _VALID_TYPES:
        raise bad_request(f"题型只能是 {'/'.join(sorted(_VALID_TYPES))}")
    if not (data.get("stem") or "").strip():
        raise bad_request("题干不能为空")
    difficulty = (data.get("difficulty") or "").strip()
    if difficulty not in _VALID_DIFFICULTY:
        raise bad_request("难度只能是 easy / medium / hard")
    if float(data.get("score") or 0) <= 0:
        raise bad_request("满分必须大于 0")
    if qtype == "choice":
        options = data.get("options") or []
        if len(options) < 2:
            raise bad_request("选择题至少要有两个选项")
        keys = {str(o.get("key") or "").strip().upper() for o in options
                if isinstance(o, dict)}
        if data.get("answer_key") and data["answer_key"].strip().upper() not in keys:
            raise bad_request("answer_key 不在选项里")
