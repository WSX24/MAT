"""助教 API 契约（题库 / 作业 / 判分 / 错题 / 薄弱点 / 概念图）。

这些用例守的是**产品口径**，不是实现细节：

* 学生可见接口**永不含** `answer` / `answer_key` / `rubric` / `step_model`
* 重复交卷 → 409（想重判走 regrade）
* 存疑题（`verdict=suspect`）不计成绩、不进错题本
* 薄弱点重算幂等
* 没有 key 时判分不 500，只降级（`degraded=1`）
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.modules.teaching_flow.classroom.app import create_app  # noqa: E402
from backend.modules.teaching_flow.classroom.store import db  # noqa: E402


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("CLASSROOM_DB", str(tmp_path / "c.sqlite"))
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    conn = db.init_db()
    conn.execute("INSERT INTO profiles(id,name,created_at) VALUES('p1','我','2026-01-01T00:00:00')")
    conn.execute("INSERT INTO courses(id,title,subject,source,created_at,updated_at)"
                 " VALUES('c1','测试课','数学','run','2026-01-01','2026-01-01')")
    conn.execute("INSERT INTO units(id,course_id,chapter,title,order_index,slides,est_sec)"
                 " VALUES('u1','c1','第1章','导数','1',10,600)")
    conn.commit()
    conn.close()
    with TestClient(create_app()) as c:
        yield c


CHOICE = {"type": "choice", "stem": "f'(1)=?",
          "options": [{"key": "A", "text": "0"}, {"key": "B", "text": "1"}],
          "answer_key": "A", "kp": ["derivative-slope"],
          "difficulty": "easy", "score": 2}

SHORT = {"type": "short", "stem": "说明导数的几何意义", "answer": "切线斜率",
         "rubric": [{"id": "p1", "text": "切线斜率", "weight": 0.6,
                     "aliases": ["切线的斜率"]},
                    {"id": "p2", "text": "瞬时变化率", "weight": 0.4,
                     "aliases": ["瞬时速率"]}],
         "kp": ["derivative-geometry"], "difficulty": "medium", "score": 8}


def _import(client, items=None, unit_id="u1"):
    r = client.post("/api/v1/questions/import",
                    json={"unit_id": unit_id, "items": items or [CHOICE, SHORT]})
    assert r.status_code == 200, r.text
    return r.json()


# ===========================================================================
# 题库
# ===========================================================================

def test_import_and_list(client):
    body = _import(client)
    assert body["added"] == 2
    r = client.get("/api/v1/questions", params={"unit_id": "u1"})
    assert r.status_code == 200
    assert r.json()["total"] == 2


def test_public_view_never_leaks_answers(client):
    _import(client)
    item = client.get("/api/v1/questions", params={"unit_id": "u1"}).json()["items"][0]
    for forbidden in ("answer", "answer_key", "rubric", "step_model"):
        assert forbidden not in item, forbidden


def test_rubric_endpoint_gives_grading_basis(client):
    ids = _import(client)["ids"]
    r = client.get(f"/api/v1/questions/{ids[1]}/rubric")
    assert r.status_code == 200
    assert r.json()["rubric"][0]["id"] == "p1"


def test_import_rejects_short_without_rubric(client):
    bad = dict(SHORT, rubric=[])
    r = client.post("/api/v1/questions/import",
                    json={"unit_id": "u1", "items": [bad]})
    assert r.status_code == 400
    assert "rubric" in r.json()["message"]


def test_import_rejects_calc_without_step_model(client):
    bad = {"type": "calc", "stem": "求切线", "score": 10,
           "kp": ["derivative-geometry"]}
    r = client.post("/api/v1/questions/import",
                    json={"unit_id": "u1", "items": [bad]})
    assert r.status_code == 400
    assert "step_model" in r.json()["message"]


def test_import_rejects_bad_difficulty(client):
    bad = dict(CHOICE, difficulty="中等偏难")
    r = client.post("/api/v1/questions/import",
                    json={"unit_id": "u1", "items": [bad]})
    assert r.status_code == 400


def test_import_rejects_answer_key_outside_options(client):
    bad = dict(CHOICE, answer_key="E")
    r = client.post("/api/v1/questions/import",
                    json={"unit_id": "u1", "items": [bad]})
    assert r.status_code == 400


def test_import_creates_kp_nodes(client):
    _import(client)
    r = client.get("/api/v1/kp-graph", params={"course_id": "c1"})
    ids = {n["id"] for n in r.json()["nodes"]}
    assert {"derivative-slope", "derivative-geometry"} <= ids


def test_patch_quality_and_filter(client):
    ids = _import(client)["ids"]
    r = client.patch(f"/api/v1/questions/{ids[0]}/quality",
                     json={"flag": "suspect", "note": "答案有误"})
    assert r.status_code == 200
    assert client.get("/api/v1/questions",
                      params={"unit_id": "u1"}).json()["total"] == 1
    assert client.get("/api/v1/questions",
                      params={"unit_id": "u1", "quality": "suspect"}
                      ).json()["total"] == 1


def test_patch_quality_rejects_bad_flag(client):
    ids = _import(client)["ids"]
    assert client.patch(f"/api/v1/questions/{ids[0]}/quality",
                        json={"flag": "garbage"}).status_code == 400


def test_delete_is_soft(client):
    ids = _import(client)["ids"]
    assert client.delete(f"/api/v1/questions/{ids[0]}").status_code == 200
    assert client.get("/api/v1/questions",
                      params={"unit_id": "u1"}).json()["total"] == 1
    # 仍然查得到（source='deleted'），历史 submission 不会指空
    assert client.get(f"/api/v1/questions/{ids[0]}/rubric").status_code == 200


# ===========================================================================
# 作业 / 交卷
# ===========================================================================

def test_auto_assemble_and_get(client):
    _import(client)
    r = client.post("/api/v1/assignments", json={"profile_id": "p1", "unit_id": "u1"})
    assert r.status_code == 200
    aid = r.json()["id"]

    detail = client.get(f"/api/v1/assignments/{aid}").json()
    assert len(detail["questions"]) == 2
    for q in detail["questions"]:
        assert "answer_key" not in q and "rubric" not in q


def test_auto_assemble_excludes_suspect(client):
    ids = _import(client)["ids"]
    client.patch(f"/api/v1/questions/{ids[0]}/quality", json={"flag": "suspect"})
    r = client.post("/api/v1/assignments", json={"profile_id": "p1", "unit_id": "u1"})
    assert r.json()["question_count"] == 1


def test_assignment_requires_questions(client):
    r = client.post("/api/v1/assignments", json={"profile_id": "p1", "unit_id": "u1"})
    assert r.status_code == 400
    assert "还没有可练的题" in r.json()["message"]


def test_submit_grades_and_reports_weak_points(client):
    ids = _import(client)["ids"]
    aid = client.post("/api/v1/assignments",
                      json={"profile_id": "p1", "unit_id": "u1"}).json()["id"]
    r = client.post(f"/api/v1/assignments/{aid}/submit", json={"answers": [
        {"question_id": ids[0], "answer": "A"},
        {"question_id": ids[1], "answer": "导数的几何意义是切线的斜率，也就是瞬时变化率"},
    ]})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "graded"
    assert body["score"] == 10.0
    assert len(body["items"]) == 2
    assert body["weak_points"]


def test_submit_twice_is_conflict(client):
    ids = _import(client)["ids"]
    aid = client.post("/api/v1/assignments",
                      json={"profile_id": "p1", "unit_id": "u1"}).json()["id"]
    payload = {"answers": [{"question_id": ids[0], "answer": "A"}]}
    assert client.post(f"/api/v1/assignments/{aid}/submit", json=payload).status_code == 200
    r = client.post(f"/api/v1/assignments/{aid}/submit", json=payload)
    assert r.status_code == 409
    assert r.json()["code"] == "conflict"


def test_submit_rejects_foreign_question(client):
    ids = _import(client)["ids"]
    aid = client.post("/api/v1/assignments",
                      json={"profile_id": "p1", "unit_id": "u1"}).json()["id"]
    r = client.post(f"/api/v1/assignments/{aid}/submit",
                    json={"answers": [{"question_id": "q-not-mine", "answer": "A"}]})
    assert r.status_code == 400


def test_submit_without_key_degrades_not_500(client):
    """没有 DEEPSEEK_API_KEY：主观题走规则兜底，`degraded=1`，接口照常 200。"""
    ids = _import(client)["ids"]
    aid = client.post("/api/v1/assignments",
                      json={"profile_id": "p1", "unit_id": "u1"}).json()["id"]
    body = client.post(f"/api/v1/assignments/{aid}/submit", json={"answers": [
        {"question_id": ids[1], "answer": "切线的斜率"}]}).json()
    item = next(i for i in body["items"] if i["type"] == "short")
    assert item["degraded"] is True
    assert item["verdict"] in ("correct", "partial", "wrong")


def test_regrade_creates_new_rows_not_overwrite(client):
    ids = _import(client)["ids"]
    aid = client.post("/api/v1/assignments",
                      json={"profile_id": "p1", "unit_id": "u1"}).json()["id"]
    client.post(f"/api/v1/assignments/{aid}/submit", json={"answers": [
        {"question_id": ids[0], "answer": "A"}]})
    r = client.post(f"/api/v1/assignments/{aid}/regrade", json={})
    assert r.status_code == 200
    assert r.json()["regraded"] == 1
    subs = client.get("/api/v1/submissions", params={"assignment_id": aid}).json()["items"]
    assert len(subs) == 2
    assert sum(1 for s in subs if s["regrade_of"]) == 1


# ===========================================================================
# 错题本 / 薄弱点
# ===========================================================================

def test_mistakes_grouped_by_kp(client):
    ids = _import(client)["ids"]
    aid = client.post("/api/v1/assignments",
                      json={"profile_id": "p1", "unit_id": "u1"}).json()["id"]
    client.post(f"/api/v1/assignments/{aid}/submit", json={"answers": [
        {"question_id": ids[0], "answer": "B"}]})     # 错
    body = client.get("/api/v1/profiles/p1/mistakes").json()
    assert body["total"] == 1
    assert body["groups"][0]["kp"] == "derivative-slope"


def test_mark_mastered_needs_evidence(client):
    ids = _import(client)["ids"]
    aid = client.post("/api/v1/assignments",
                      json={"profile_id": "p1", "unit_id": "u1"}).json()["id"]
    client.post(f"/api/v1/assignments/{aid}/submit", json={"answers": [
        {"question_id": ids[0], "answer": "B"}]})
    r = client.patch(f"/api/v1/profiles/p1/mistakes/{ids[0]}",
                     json={"status": "mastered"})
    assert r.status_code == 400
    assert "证据" in r.json()["message"]


def test_mark_reviewing_ok(client):
    ids = _import(client)["ids"]
    aid = client.post("/api/v1/assignments",
                      json={"profile_id": "p1", "unit_id": "u1"}).json()["id"]
    client.post(f"/api/v1/assignments/{aid}/submit", json={"answers": [
        {"question_id": ids[0], "answer": "B"}]})
    r = client.patch(f"/api/v1/profiles/p1/mistakes/{ids[0]}",
                     json={"status": "reviewing"})
    assert r.status_code == 200


def test_weak_points_recompute_is_idempotent(client):
    ids = _import(client)["ids"]
    aid = client.post("/api/v1/assignments",
                      json={"profile_id": "p1", "unit_id": "u1"}).json()["id"]
    client.post(f"/api/v1/assignments/{aid}/submit", json={"answers": [
        {"question_id": ids[0], "answer": "B"}]})
    first = client.get("/api/v1/profiles/p1/weak-points").json()
    client.post("/api/v1/profiles/p1/weak-points/recompute")
    second = client.get("/api/v1/profiles/p1/weak-points").json()
    assert first["items"] == second["items"]


def test_weak_points_shape(client):
    _import(client)
    body = client.get("/api/v1/profiles/p1/weak-points").json()
    assert "ability" in body
    for item in body["items"]:
        assert 0.0 <= item["p_mastery"] <= 1.0
        assert item["level"] in ("weak", "normal", "strong")


def test_unknown_profile_is_404(client):
    assert client.get("/api/v1/profiles/nope/mistakes").status_code == 404
    assert client.get("/api/v1/profiles/nope/weak-points").status_code == 404


# ===========================================================================
# 概念图 / 溯源
# ===========================================================================

def test_kp_graph_after_import(client):
    _import(client)
    body = client.get("/api/v1/kp-graph", params={"course_id": "c1"}).json()
    assert body["totals"]["nodes"] == 2
    assert all(n["kind"] == "semantic" for n in body["nodes"])


def test_kp_graph_rebuild_skips_without_plan(client):
    _import(client)
    r = client.post("/api/v1/kp-graph/rebuild", json={"course_id": "c1"})
    assert r.status_code == 200
    assert r.json()["skipped"] is True
    # 手工建的节点没被抹掉
    assert client.get("/api/v1/kp-graph",
                      params={"course_id": "c1"}).json()["totals"]["nodes"] == 2


def test_prereq_endpoint(client):
    _import(client)
    body = client.get("/api/v1/kp-graph/derivative-geometry/prereq").json()
    assert body["kp"] == "derivative-geometry"
    assert isinstance(body["prereq"], list)


def test_trace_endpoint(client):
    ids = _import(client)["ids"]
    aid = client.post("/api/v1/assignments",
                      json={"profile_id": "p1", "unit_id": "u1"}).json()["id"]
    client.post(f"/api/v1/assignments/{aid}/submit", json={"answers": [
        {"question_id": ids[0], "answer": "B"}]})
    body = client.get(f"/api/v1/profiles/p1/trace/{ids[0]}").json()
    assert "root_cause" in body


def test_rebuild_requires_course(client):
    assert client.post("/api/v1/kp-graph/rebuild", json={}).status_code == 400
    assert client.post("/api/v1/kp-graph/rebuild",
                       json={"course_id": "nope"}).status_code == 404
