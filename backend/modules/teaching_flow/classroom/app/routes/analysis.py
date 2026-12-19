"""错题本 / 薄弱点 / 概念图（助教文档 §3.2 / §3.4）。

这一组全是**读 + 重算**，没有一处调 LLM：

* 薄弱点走 BKT（`analysis.bkt_update`），确定性、幂等；
* 溯源走概念图前置链；
* 概念图重建只读 `plan.json`。

`PATCH /profiles/{id}/mistakes/{qid}` 标"已掌握"必须先过 `evidence_sufficient`
—— 学生说一句"我懂了"不算证据（§9.3 决策点 D-a）。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from backend.modules.teaching_flow.classroom.store import repo, repo_assistant as ra

from .. import deps
from ..errors import bad_request, not_found

log = logging.getLogger("classroom.app")

router = APIRouter(prefix="/api/v1", tags=["analysis"])


class MistakePatchIn(BaseModel):
    status: str = ""


class RebuildIn(BaseModel):
    course_id: str = ""


class UnitKpsIn(BaseModel):
    kp_ids: list[str] = []


# ===========================================================================
# 错题本（A-04）
# ===========================================================================

@router.get("/profiles/{profile_id}/mistakes")
def list_mistakes(profile_id: str, unit_id: str = "", kp: str = "",
                  status: str = "", conn=Depends(deps.get_conn)) -> dict:
    """错题本。**按 kp 分组**返回（学生要看到"我哪块最差"）。"""
    if repo.get_profile(conn, profile_id) is None:
        raise not_found("这个档案")

    from backend.modules.teaching_flow.classroom.agents.assistant import analysis

    rows = analysis.list_mistakes(conn, profile_id, unit_id=unit_id, kp=kp, status=status)
    mastery = {w["kp"]: w for w in analysis.list_weak_points(conn, profile_id)}

    groups: dict[str, dict] = {}
    for row in rows:
        kps = row.get("kp") or ["（未归类）"]
        for one in kps:
            g = groups.setdefault(one, {"kp": one, "items": [],
                                        "p_mastery": mastery.get(one, {}).get("p_mastery"),
                                        "level": mastery.get(one, {}).get("level")})
            g["items"].append({
                "question_id": row["question_id"], "type": row.get("type"),
                "stem": row.get("stem"), "wrong_times": row.get("wrong_times"),
                "last_wrong_at": row.get("last_wrong_at"), "status": row.get("status"),
                "difficulty": row.get("difficulty"), "max_score": row.get("max_score"),
            })
    return {"profile_id": profile_id, "total": len(rows),
            "groups": sorted(groups.values(),
                             key=lambda g: (g.get("p_mastery") is None,
                                            g.get("p_mastery") or 1.0))}


@router.patch("/profiles/{profile_id}/mistakes/{question_id}")
def patch_mistake(profile_id: str, question_id: str, body: MistakePatchIn,
                  conn=Depends(deps.get_conn)) -> dict:
    """改错题状态。→ `mastered` 需要证据（至少 2 道同 kp 题做对）。"""
    if body.status not in ("open", "reviewing", "mastered"):
        raise bad_request("status 只能是 open / reviewing / mastered")

    row = conn.execute(
        "SELECT * FROM mistakes WHERE profile_id=? AND question_id=?",
        (profile_id, question_id),
    ).fetchone()
    if row is None:
        raise not_found("这道错题")

    if body.status == "mastered":
        from backend.modules.teaching_flow.classroom.agents.assistant import analysis, verifiers

        evidence = _evidence_count(conn, profile_id, question_id)
        check = verifiers.run_verifiers(
            ("evidence_sufficient",),
            {"verdict": "wrong", "evidence_count": evidence},
            {"need": 2, "evidence_count": evidence},
        )
        if not check["ok"]:
            raise bad_request("还差一点证据：同一知识点至少 2 道题做对才能标已掌握")
        analysis.mark_mastered(conn, profile_id, question_id, evidence_count=evidence)
    else:
        conn.execute(
            "UPDATE mistakes SET status=? WHERE profile_id=? AND question_id=?",
            (body.status, profile_id, question_id),
        )
    conn.commit()
    return {"ok": True, "status": body.status}


def _evidence_count(conn, profile_id: str, question_id: str) -> int:
    """同 kp 上做对的次数（作为"已掌握"的证据）。"""
    from backend.modules.teaching_flow.classroom.agents.assistant import analysis, kp_graph

    q = ra.get_question(conn, question_id)
    kps = [k for k in (q or {}).get("kp") or [] if kp_graph.is_semantic(k)]
    if not kps:
        return 0
    marks = ",".join("?" * len(kps))
    rows = conn.execute(
        f"SELECT q.kp AS kp FROM submissions s JOIN questions q ON q.id=s.question_id"
        f" WHERE s.profile_id=? AND s.verdict='correct'",
        (profile_id,),
    ).fetchall()
    n = 0
    for r in rows:
        if set(_kp_list(r["kp"])) & set(kps):
            n += 1
    return n


def _kp_list(raw) -> list[str]:
    from backend.modules.teaching_flow.classroom.store.repo_assistant import _str_list

    return _str_list(raw)


# ===========================================================================
# 薄弱点（A-05）
# ===========================================================================

@router.get("/profiles/{profile_id}/weak-points")
def list_weak_points(profile_id: str, course_id: str = "",
                     level: str = "", conn=Depends(deps.get_conn)) -> dict:
    if repo.get_profile(conn, profile_id) is None:
        raise not_found("这个档案")

    from backend.modules.teaching_flow.classroom.agents.assistant import analysis

    rows = analysis.list_weak_points(conn, profile_id, level=level)
    if course_id:
        allowed = {n["id"] for n in _nodes(conn, course_id)}
        rows = [r for r in rows if r["kp"] in allowed]
    return {
        "profile_id": profile_id,
        "ability": analysis.ability_of(conn, profile_id),
        "items": [{"kp": r["kp"], "name": r.get("name") or r["kp"],
                   "p_mastery": r["p_mastery"], "level": r["level"],
                   "attempts": r["attempts"], "wrong": r["wrong"],
                   "score_rate": r["score_rate"]} for r in rows],
        "total": len(rows),
    }


@router.post("/profiles/{profile_id}/weak-points/recompute")
def recompute_weak_points(profile_id: str, conn=Depends(deps.get_conn)) -> dict:
    """全量回放 → BKT 重算。**幂等**：跑几次结果一样。"""
    if repo.get_profile(conn, profile_id) is None:
        raise not_found("这个档案")

    from backend.modules.teaching_flow.classroom.agents.assistant import analysis

    rows = analysis.recompute_weak_points(conn, profile_id)
    conn.commit()
    log.info("重算薄弱点 profile=%s kp=%s", profile_id, len(rows))
    return {"ok": True, "recomputed": len(rows)}


# ===========================================================================
# 概念图（§3.2）
# ===========================================================================

@router.get("/kp-graph")
def kp_graph(course_id: str = "", unit_id: str = "",
             conn=Depends(deps.get_conn)) -> dict:
    from backend.modules.teaching_flow.classroom.agents.assistant import kp_graph as G

    if unit_id and not course_id:
        unit = repo.get_unit(conn, unit_id)
        if unit is None:
            raise not_found("这个单元")
        course_id = str(unit.get("course_id") or "")

    # 单元有 kp_ids 时必须从单元映射读全局知识库，不能再按节点的 unit_id 过滤。
    nodes = G.nodes_of_unit(conn, unit_id) if unit_id else (
        G.nodes_of_course(conn, course_id) if course_id else [])
    allowed = {n["id"] for n in nodes}
    edges = [e for e in G.edges_of_course(conn, course_id)
             if e["src_kp"] in allowed and e["dst_kp"] in allowed] if course_id else []
    return {
        "course_id": course_id,
        "nodes": [{"id": n["id"], "name": n.get("name") or n["id"],
                   "kind": n.get("kind"), "difficulty": n.get("difficulty"),
                   "unit_id": n.get("unit_id")} for n in nodes],
        "edges": [{"src": e["src_kp"], "dst": e["dst_kp"], "kind": e["kind"]}
                  for e in edges],
        "totals": {"nodes": len(nodes), "edges": len(edges)},
    }


@router.get("/kb/search")
def kb_search(q: str = "", subject: str = "", limit: int = 12,
              conn=Depends(deps.get_conn)) -> dict:
    """给交互式建课提供知识库候选。只搜索，不替用户做最终绑定。"""
    from backend.modules.teaching_flow.classroom.store import kb_repo

    items = kb_repo.search_kps(conn, q, subject=subject, limit=limit)
    return {"query": q, "subject": subject, "total": len(items), "items": items}


@router.put("/units/{unit_id}/kps")
def set_unit_kps(unit_id: str, payload: UnitKpsIn,
                 conn=Depends(deps.get_conn)) -> dict:
    """用户确认单元与知识库的映射；不存在的 id 直接 400，不静默丢。"""
    from backend.modules.teaching_flow.classroom.store import kb_repo

    unit = repo.get_unit(conn, unit_id)
    if unit is None:
        raise not_found("这个单元")
    valid, missing = kb_repo.validate_kp_ids(conn, payload.kp_ids)
    if missing:
        raise bad_request("这些知识点不存在：" + "、".join(missing[:5]))
    repo.set_unit_kps(conn, unit_id, valid)
    return {"unit_id": unit_id, "kp_ids": valid,
            "nodes": kb_repo.nodes_by_ids(conn, valid)}


@router.get("/kp-graph/{kp}/prereq")
def kp_prereq(kp: str, depth: int = 3, conn=Depends(deps.get_conn)) -> dict:
    """前置链（Q-04 溯源用）。防环、按 depth 截断。"""
    from backend.modules.teaching_flow.classroom.agents.assistant import kp_graph as G

    chain = G.prereq_chain(conn, kp, depth=depth)
    return {"kp": kp, "prereq": chain, "depth": depth}


@router.post("/kp-graph/rebuild")
def rebuild_kp_graph(body: RebuildIn, conn=Depends(deps.get_conn)) -> dict:
    """从 `plan.json` 重建概念图（幂等）。"""
    course_id = (body.course_id or "").strip()
    if not course_id:
        raise bad_request("要指定 course_id")
    if repo.get_course(conn, course_id) is None:
        raise not_found("这门课")

    from backend.modules.teaching_flow.classroom.agents.assistant import kp_graph as G

    result = G.rebuild(conn, course_id=course_id)
    conn.commit()
    log.info("重建概念图 course=%s nodes=%s edges=%s semantic=%s",
             course_id, result["nodes"], result["edges"], result["semantic"])
    return {"ok": True, **result}


# ===========================================================================
# 溯源（Q-04）
# ===========================================================================

@router.get("/profiles/{profile_id}/trace/{question_id}")
def trace(profile_id: str, question_id: str, depth: int = 3,
          conn=Depends(deps.get_conn)) -> dict:
    """这道题为什么错：沿前置链找最早失守的一环。"""
    if repo.get_profile(conn, profile_id) is None:
        raise not_found("这个档案")

    from backend.modules.teaching_flow.classroom.agents.assistant import analysis

    return analysis.trace_root_cause(conn, profile_id, question_id, depth=depth)


def _nodes(conn, course_id: str) -> list[dict]:
    from backend.modules.teaching_flow.classroom.agents.assistant import kp_graph as G

    return G.nodes_of_course(conn, course_id)
