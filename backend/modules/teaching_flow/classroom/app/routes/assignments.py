"""作业与作答（助教文档 §3.3）。

三条产品口径：

* **作业从哪来**：学生学完一个单元，系统出题（教师侧），课后小结页给「练 N 道题」按钮。
  所以 `POST /assignments` 的典型调用方是前端点"练"，不是老师布置。
* **提交不覆盖**：已 `graded` 再提交 → 409。想重判走 `regrade`（写新行，`regrade_of` 指向旧的）。
* **学生接口不含答案**：`GET /assignments/{id}` 只给 `public_view`。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from backend.modules.teaching_flow.classroom.store import repo, repo_assistant as ra

from .. import deps
from ..errors import ApiError, bad_request, not_found

log = logging.getLogger("classroom.app")

router = APIRouter(prefix="/api/v1", tags=["assignments"])


class AssignmentIn(BaseModel):
    profile_id: str = ""
    unit_id: str = ""
    question_ids: list[str] = Field(default_factory=list)
    count: int = 0
    title: str = ""
    exclude_done: bool = False


class AnswerIn(BaseModel):
    question_id: str = ""
    answer: str = ""


class SubmitIn(BaseModel):
    answers: list[AnswerIn] = Field(default_factory=list)


class RegradeIn(BaseModel):
    question_ids: list[str] = Field(default_factory=list)


@router.post("/assignments")
def create_assignment(body: AssignmentIn, conn=Depends(deps.get_conn)) -> dict:
    """建作业。不传 `question_ids` 就走自动组卷（§3.3.1）。"""
    pid = (body.profile_id or "").strip() or repo.active_profile_id(conn)
    if not pid or repo.get_profile(conn, pid) is None:
        raise not_found("这个档案")

    unit_id = (body.unit_id or "").strip()
    unit = repo.get_unit(conn, unit_id) if unit_id else None
    if unit is None:
        raise not_found("这个单元")

    if body.question_ids:
        qids = [q for q in body.question_ids if q.strip()]
        missing = [q for q in qids if ra.get_question(conn, q) is None]
        if missing:
            raise not_found("这些题目：" + ", ".join(missing[:3]))
    else:
        qids, served = auto_assemble(conn, unit_id=unit_id, pid=pid,
                                     count=body.count, exclude_done=body.exclude_done)
        if not qids:
            raise bad_request("这个单元还没有可练的题")
        if body.count and served < body.count:
            log.info("组卷题量不足 unit=%s requested=%s served=%s",
                     unit_id, body.count, served)

    row = ra.create_assignment(conn, profile_id=pid, unit_id=unit_id,
                               question_ids=qids, title=body.title)
    conn.commit()
    log.info("建作业 id=%s unit=%s 题数=%s", row.get("id"), unit_id, len(qids))
    return {"id": row["id"], "question_count": len(qids),
            "requested": body.count or len(qids), "served": len(qids)}


@router.get("/assignments")
def list_assignments(profile_id: str = "", unit_id: str = "", status: str = "",
                     conn=Depends(deps.get_conn)) -> dict:
    pid = (profile_id or "").strip() or repo.active_profile_id(conn)
    rows = ra.list_assignments(conn, profile_id=pid, unit_id=unit_id, status=status)
    items = []
    for row in rows:
        summary = ra.assignment_summary(conn, row["id"])
        items.append({
            "id": row["id"], "unit_id": row["unit_id"], "title": row["title"],
            "status": row["status"], "created_at": row["created_at"],
            **summary,
        })
    return {"items": items, "total": len(items)}


@router.get("/assignments/{assignment_id}")
def get_assignment(assignment_id: str, conn=Depends(deps.get_conn)) -> dict:
    """题目（**不含答案与 rubric**）。"""
    row = ra.get_assignment(conn, assignment_id)
    if row is None:
        raise not_found("这个作业")
    questions = []
    for qid in row["question_ids"]:
        q = ra.get_question(conn, qid)
        if q is not None:
            questions.append(ra.public_view(q))
    return {"id": row["id"], "unit_id": row["unit_id"], "title": row["title"],
            "status": row["status"], "questions": questions,
            **ra.assignment_summary(conn, assignment_id)}


@router.post("/assignments/{assignment_id}/submit")
async def submit(assignment_id: str, body: SubmitIn, conn=Depends(deps.get_conn)) -> dict:
    """交卷判分。已判分的作业再交 → 409（想重判走 regrade）。"""
    row = ra.get_assignment(conn, assignment_id)
    if row is None:
        raise not_found("这个作业")
    if row["status"] == "graded":
        raise ApiError(409, "这份作业已经交过了；想重判请用 regrade", "conflict")
    if not body.answers:
        raise bad_request("没有提交任何答案")

    expected = set(row["question_ids"])
    got = {a.question_id for a in body.answers if a.question_id}
    unknown = got - expected
    if unknown:
        raise bad_request("提交的答案里有不属于这份作业的题目")

    from backend.modules.teaching_flow.classroom.agents.assistant import analysis, grading, verifiers

    llm = deps.llm_for_chat()      # 没配 key 时是 None → 判分回落规则，不报错
    items: list[dict] = []
    for ans in body.answers:
        q = ra.get_question(conn, ans.question_id)
        if q is None:
            continue
        result = await grading.grade_question_async(q, ans.answer, llm=llm)

        # 外部可判定的校验（§4.2）：任何一项失败都降级成 suspect，不给分数
        check = verifiers.run_verifiers(
            ("score_bounds", "points_coverage", "step_monotonic"), result,
            {"question": q, "point_hits": (result.get("detail") or {}).get("points")},
        )
        if not check["ok"]:
            result = {"score": None, "max_score": result.get("max_score") or 0,
                      "verdict": "suspect", "degraded": result.get("degraded", False),
                      "detail": {**(result.get("detail") or {}),
                                 "verifier": check["results"],
                                 "reason": "; ".join(r["why"] for r in check["results"]
                                                     if not r["ok"])}}
        result["verifier"] = check["results"]

        ra.insert_submission(conn, assignment_id=assignment_id, profile_id=row["profile_id"],
                             question_id=ans.question_id, answer=ans.answer, result=result)
        analysis.record_mistake(conn, row["profile_id"], q, result)

        items.append({
            "question_id": ans.question_id, "type": q["type"],
            "verdict": result.get("verdict"), "score": result.get("score"),
            "max_score": result.get("max_score"),
            "point_hits": (result.get("detail") or {}).get("points"),
            "step_align": (result.get("detail") or {}).get("steps"),
            "degraded": bool(result.get("degraded")),
            **({"note": (result.get("detail") or {}).get("reason")}
               if result.get("verdict") == "suspect" else {}),
        })

    ra.set_assignment_status(conn, assignment_id, "graded")
    weak = analysis.recompute_weak_points(conn, row["profile_id"])
    conn.commit()

    summary = ra.assignment_summary(conn, assignment_id)
    log.info("交卷 assignment=%s items=%s suspect=%s", assignment_id, len(items),
             sum(1 for i in items if i["verdict"] == "suspect"))
    return {"assignment_id": assignment_id, "status": "graded", **summary,
            "items": items,
            "weak_points": [{"kp": w["kp"], "name": w.get("name") or w["kp"],
                             "p_mastery": w["p_mastery"], "level": w["level"],
                             "score_rate": w["score_rate"]} for w in weak]}


@router.post("/assignments/{assignment_id}/regrade")
async def regrade(assignment_id: str, body: RegradeIn,
                  conn=Depends(deps.get_conn)) -> dict:
    """重判：写新行，`regrade_of` 指向旧行（**不覆盖历史**，D2）。"""
    row = ra.get_assignment(conn, assignment_id)
    if row is None:
        raise not_found("这个作业")

    subs = ra.list_submissions(conn, assignment_id=assignment_id)
    latest: dict[str, dict] = {}
    for sub in subs:                       # list 是倒序，第一次见到就是最新
        latest.setdefault(sub["question_id"], sub)

    wanted = set(body.question_ids) if body.question_ids else set(latest)
    if not wanted:
        raise bad_request("这份作业还没有可重判的作答")

    from backend.modules.teaching_flow.classroom.agents.assistant import analysis, grading, verifiers

    llm = deps.llm_for_chat()
    n = 0
    for qid in wanted:
        old = latest.get(qid)
        if old is None:
            continue
        q = ra.get_question(conn, qid)
        if q is None:
            continue
        result = await grading.grade_question_async(q, old["answer"], llm=llm)
        check = verifiers.run_verifiers(
            ("score_bounds", "points_coverage", "step_monotonic"), result,
            {"question": q, "point_hits": (result.get("detail") or {}).get("points")},
        )
        result["verifier"] = check["results"]
        if not check["ok"]:
            result = {**result, "score": None, "verdict": "suspect"}
        ra.insert_submission(conn, assignment_id=assignment_id,
                             profile_id=row["profile_id"], question_id=qid,
                             answer=old["answer"], result=result, regrade_of=old["id"])
        n += 1

    analysis.recompute_weak_points(conn, row["profile_id"])
    conn.commit()
    log.info("重判 assignment=%s n=%s", assignment_id, n)
    return {"regraded": n, **ra.assignment_summary(conn, assignment_id)}


@router.get("/submissions")
def list_submissions(assignment_id: str = "", profile_id: str = "",
                     conn=Depends(deps.get_conn)) -> dict:
    rows = ra.list_submissions(conn, assignment_id=assignment_id, profile_id=profile_id)
    return {"items": rows, "total": len(rows)}


@router.get("/submissions/{submission_id}")
def get_submission(submission_id: str, conn=Depends(deps.get_conn)) -> dict:
    row = ra.get_submission(conn, submission_id)
    if row is None:
        raise not_found("这条作答")
    return row


def auto_assemble(conn, *, unit_id: str, pid: str, count: int = 0,
                  exclude_done: bool = False) -> tuple[list[str], int]:
    """自动组卷（§3.3.1）：**纯 SQL 选择，不调 LLM**。

    1. 过滤 `available` 且非 `suspect`
    2. 按难度分桶，目标 40/40/20
    3. 打散：同 kp 不连续放
    4. 不足就跨桶补，仍不足则有多少给多少
    """
    pool = ra.list_questions(conn, unit_id=unit_id, status="available", limit=200)
    pool = [q for q in pool if (q.get("quality_flag") or "ok") != "suspect"]
    if exclude_done:
        done = {s["question_id"] for s in ra.list_submissions(conn, profile_id=pid,
                                                             limit=500)
                if s.get("verdict") == "correct"}
        pool = [q for q in pool if q["id"] not in done]
    if not pool:
        return [], 0

    want = int(count) if count and count > 0 else len(pool)
    want = min(want, 12, len(pool))

    buckets: dict[str, list[dict]] = {"easy": [], "medium": [], "hard": []}
    for q in pool:
        buckets.setdefault(q.get("difficulty") or "medium", []).append(q)

    target = {"easy": round(want * 0.4), "medium": round(want * 0.4)}
    target["hard"] = max(0, want - target["easy"] - target["medium"])

    picked: list[dict] = []
    for level in ("easy", "medium", "hard"):
        picked.extend(buckets[level][:target[level]])
    # 跨桶补（保持确定性顺序）
    for q in pool:
        if len(picked) >= want:
            break
        if q not in picked:
            picked.append(q)

    return _spread_by_kp(picked[:want]), len(picked[:want])


def _spread_by_kp(questions: list[dict]) -> list[str]:
    """同 kp 的题不连续放：连续三道考同一个点，练起来像重复劳动。"""
    remaining = list(questions)
    out: list[dict] = []
    last_kp = ""
    while remaining:
        pick = None
        for q in remaining:
            kps = q.get("kp") or []
            if not kps or kps[0] != last_kp:
                pick = q
                break
        if pick is None:
            pick = remaining[0]
        remaining.remove(pick)
        out.append(pick)
        kps = pick.get("kp") or []
        last_kp = kps[0] if kps else ""
    return [q["id"] for q in out]
