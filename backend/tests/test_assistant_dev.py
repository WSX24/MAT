"""dev 面板 + 占位题（S3）。

为什么这些接口值得测：**没有它们，Agent 与对话 LLM 在运维上无法区分**。
默认关的时候必须和"没有这个路由"一模一样（404）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.modules.teaching_flow.classroom.app import create_app  # noqa: E402
from backend.modules.teaching_flow.classroom.store import db, repo_assistant as ra  # noqa: E402


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("CLASSROOM_DB", str(tmp_path / "c.sqlite"))
    monkeypatch.setenv("CLASSROOM_DEV", "1")
    from backend.modules.teaching_flow.classroom.app import deps

    deps.reset_settings_cache()
    c = db.init_db()
    c.execute("INSERT INTO profiles(id,name,created_at) VALUES('p1','我','2026-01-01')")
    c.execute("INSERT INTO courses(id,title,source,created_at,updated_at)"
              " VALUES('c1','课','run','2026-01-01','2026-01-01')")
    c.execute("INSERT INTO units(id,course_id,chapter,title,order_index)"
              " VALUES('u1','c1','第1章','导数','1')")
    c.commit()
    c.close()
    with TestClient(create_app()) as cl:
        yield cl


@pytest.fixture()
def closed_client(tmp_path, monkeypatch):
    monkeypatch.setenv("CLASSROOM_DB", str(tmp_path / "c2.sqlite"))
    monkeypatch.delenv("CLASSROOM_DEV", raising=False)
    from backend.modules.teaching_flow.classroom.app import deps

    deps.reset_settings_cache()
    db.init_db().close()
    with TestClient(create_app()) as cl:
        yield cl


def test_dev_routes_404_when_disabled(closed_client):
    """默认关 = 路由不存在（404），不是 403。"""
    for path in ("/dev/agent-traces", "/dev/verifier-runs", "/dev/experiences"):
        assert closed_client.get(path).status_code == 404, path


def test_agent_traces_empty(client):
    body = client.get("/dev/agent-traces").json()
    assert body == {"count": 0, "items": []}


def test_agent_traces_shows_steps(client):
    conn = db.connect()
    ra.add_trace(conn, profile_id="p1", mode="tutor", goal_type="diagnose",
                 goal_text="为什么错",
                 steps=[{"reason": "先看状态", "tool": "get_student_state",
                         "result": "能力=basic", "ok": True, "rolled_back": False}],
                 outcome="done", budget_used=1, budget_max=6)
    conn.commit()
    conn.close()

    body = client.get("/dev/agent-traces", params={"profile_id": "p1"}).json()
    assert body["count"] == 1
    assert body["items"][0]["steps"][0]["tool"] == "get_student_state"


def test_verifier_runs_endpoint(client):
    conn = db.connect()
    ra.add_verifier_run(conn, trace_id="tr-1", subject_kind="submission",
                        subject_id="sub-1", verifier="score_bounds", ok=False,
                        why="分数越界")
    conn.commit()
    conn.close()

    body = client.get("/dev/verifier-runs", params={"subject_id": "sub-1"}).json()
    assert body["count"] == 1
    assert body["items"][0]["ok"] == 0


def test_experiences_endpoint(client):
    conn = db.connect()
    ra.add_experience(conn, scope="kp", kp="derivative", situation="能背不会用",
                      strategy="socratic", outcome_delta=0.4)
    conn.commit()
    conn.close()

    body = client.get("/dev/experiences").json()
    assert body["count"] == 1
    assert body["items"][0]["strategy"] == "socratic"


def test_distill_endpoint_is_idempotent(client):
    first = client.post("/dev/experiences/distill").json()
    second = client.post("/dev/experiences/distill").json()
    assert first["distilled"] == 0          # 没有对话可蒸馏
    assert second["distilled"] == 0


def test_bootstrap_questions_without_plan(client):
    body = client.post("/dev/units/u1/bootstrap-questions").json()
    assert body["added"] == 0
    assert body["warnings"]


def test_bootstrap_questions_unknown_unit(client):
    assert client.post("/dev/units/nope/bootstrap-questions").status_code == 404
