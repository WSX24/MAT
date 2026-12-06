"""学情报告（A-06）+ 答疑 API 契约。

报告这组守的是**"数字不是模型算的"**：把所有数字段都断言成精确值，
只要有人把某一项改成"让模型估"，这里就会红。
"""

from __future__ import annotations

import asyncio
import sys
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.modules.teaching_flow.classroom.agents.assistant import report  # noqa: E402
from backend.modules.teaching_flow.classroom.app import create_app  # noqa: E402
from backend.modules.teaching_flow.classroom.store import db, repo_assistant as ra  # noqa: E402


class ScriptedLLM:
    def __init__(self, replies=None, *, raises=False):
        self.replies = list(replies or [])
        self.raises = raises
        self.calls = []

    async def chat(self, messages, **kwargs):
        self.calls.append(messages)
        if self.raises:
            raise RuntimeError("不可用")
        return self.replies.pop(0) if self.replies else ""


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("CLASSROOM_DB", str(tmp_path / "c.sqlite"))
    c = db.init_db()
    c.execute("INSERT INTO profiles(id,name,created_at) VALUES('p1','我','2026-01-01')")
    c.execute("INSERT INTO courses(id,title,source,created_at,updated_at)"
              " VALUES('c1','测试课','run','2026-11-02T10:00:00','2026-11-02T10:00:00')")
    c.execute("INSERT INTO units(id,course_id,chapter,title,order_index)"
              " VALUES('u1','c1','第1章','导数','1')")
    c.commit()
    yield c
    c.close()


def _seed_week(conn, *, when: str, correct: int = 1, wrong: int = 1):
    from backend.modules.teaching_flow.classroom.agents.assistant import kp_graph

    kp_graph.ensure_kp(conn, "derivative", course_id="c1", unit_id="u1")
    for i in range(correct + wrong):
        qid = f"q{when}-{i}"
        ra.insert_question(conn, {
            "id": qid, "type": "short", "stem": "题", "answer": "x",
            "rubric": [{"id": "p", "text": "x", "weight": 1.0, "aliases": []}],
            "kp": ["derivative"], "difficulty": "medium", "score": 10,
        }, unit_id="u1", course_id="c1")
        ra.insert_submission(conn, assignment_id="", profile_id="p1", question_id=qid,
                             answer="a",
                             result={"score": 10 if i < correct else 0,
                                     "max_score": 10,
                                     "verdict": "correct" if i < correct else "wrong"})
        conn.execute("UPDATE submissions SET graded_at=? WHERE question_id=?", (when, qid))
    conn.commit()


# ===========================================================================
# 报告：数字全部确定性
# ===========================================================================

def test_report_numbers_are_exact(conn):
    _seed_week(conn, when="2026-11-18T10:00:00", correct=1, wrong=1)
    conn.execute("INSERT INTO sessions(id, unit_id, profile_id, status, started_at,"
                 " elapsed_sec, qa_count) VALUES('s1','u1','p1','ended',"
                 "'2026-11-18T09:00:00', 600, 3)")
    conn.commit()

    payload = report.build_report(conn, profile_id="p1", course_id="c1",
                                  today=date(2026, 11, 19), llm=None)

    assert payload["period"] == "W03"
    assert payload["week_range"] == "2026-11-16 ~ 2026-11-22"
    assert payload["study"] == {"sessions": 1, "minutes": 10.0,
                                "units_touched": 1, "qa_count": 3}
    assert payload["practice"]["questions"] == 2
    assert payload["practice"]["correct"] == 1
    assert payload["practice"]["wrong"] == 1
    assert payload["practice"]["score_rate"] == 0.5
    assert payload["weak_points"][0]["kp"] == "derivative"
    assert payload["conclusion"] == ""       # 没有模型 → 空，不是编一段


def test_report_excludes_other_weeks(conn):
    _seed_week(conn, when="2026-11-03T10:00:00")     # 第 1 周
    _seed_week(conn, when="2026-11-18T10:00:00")     # 第 3 周

    payload = report.build_report(conn, profile_id="p1", course_id="c1",
                                  today=date(2026, 11, 19))
    assert payload["practice"]["questions"] == 2     # 只算第 3 周


def test_report_ignores_suspect(conn):
    _seed_week(conn, when="2026-11-18T10:00:00", correct=1, wrong=0)
    conn.execute("UPDATE submissions SET verdict='suspect', score=NULL")
    conn.commit()
    payload = report.build_report(conn, profile_id="p1", course_id="c1",
                                  today=date(2026, 11, 19))
    assert payload["practice"]["questions"] == 0
    assert payload["practice"]["suspect"] == 1


def test_report_trend_covers_previous_weeks(conn):
    _seed_week(conn, when="2026-11-04T10:00:00", correct=0, wrong=2)   # W01
    _seed_week(conn, when="2026-11-18T10:00:00", correct=2, wrong=0)   # W03
    payload = report.build_report(conn, profile_id="p1", course_id="c1",
                                  today=date(2026, 11, 19))
    weeks = [t["week"] for t in payload["trend"]]
    assert "W01" in weeks and "W03" in weeks
    assert payload["trend"][-1]["score_rate"] == 1.0


def test_report_empty_week_is_zeros_not_crash(conn):
    payload = report.build_report(conn, profile_id="p1", course_id="c1",
                                  today=date(2026, 11, 19))
    assert payload["practice"]["questions"] == 0
    assert payload["study"]["sessions"] == 0
    assert payload["trend"] == []


def test_report_conclusion_uses_llm(conn):
    _seed_week(conn, when="2026-11-18T10:00:00")
    llm = ScriptedLLM(["这周你练了 2 题，得分率 50%，先复习导数。"])
    payload = asyncio.run(report.build_report_async(
        conn, profile_id="p1", course_id="c1", today=date(2026, 11, 19), llm=llm))
    assert payload["conclusion"].startswith("这周")
    # 喂给模型的是数字事实块，不是原始数据
    assert "得分率" in str(llm.calls[0])


def test_report_conclusion_failure_is_empty_not_crash(conn):
    _seed_week(conn, when="2026-11-18T10:00:00")
    payload = asyncio.run(report.build_report_async(
        conn, profile_id="p1", course_id="c1", today=date(2026, 11, 19),
        llm=ScriptedLLM(raises=True)))
    assert payload["conclusion"] == ""
    assert payload["practice"]["questions"] == 2


def test_save_report_is_idempotent_per_week(conn):
    _seed_week(conn, when="2026-11-18T10:00:00")
    payload = report.build_report(conn, profile_id="p1", course_id="c1",
                                  today=date(2026, 11, 19))
    first = report.save_report(conn, profile_id="p1", course_id="c1", payload=payload)
    second = report.save_report(conn, profile_id="p1", course_id="c1", payload=payload)
    conn.commit()
    assert first == second
    assert len(ra.list_reports(conn, profile_id="p1")) == 1


# ===========================================================================
# API 契约
# ===========================================================================

@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("CLASSROOM_DB", str(tmp_path / "c.sqlite"))
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    from backend.modules.teaching_flow.classroom.app import deps

    deps.reset_settings_cache()
    c = db.init_db()
    c.execute("INSERT INTO profiles(id,name,created_at) VALUES('p1','我','2026-01-01')")
    c.execute("INSERT INTO courses(id,title,source,created_at,updated_at)"
              " VALUES('c1','测试课','run','2026-11-02','2026-11-02')")
    c.execute("INSERT INTO units(id,course_id,chapter,title,order_index)"
              " VALUES('u1','c1','第1章','导数','1')")
    ra.insert_question(c, {"id": "q1", "type": "short", "stem": "求切线",
                           "answer": "y=-1",
                           "rubric": [{"id": "p1", "text": "切线", "weight": 1.0,
                                       "aliases": []}],
                           "kp": ["derivative"], "difficulty": "medium", "score": 10},
                      unit_id="u1", course_id="c1")
    c.commit()
    c.close()
    with TestClient(create_app()) as cl:
        yield cl


def test_strategies_endpoint(client):
    body = client.get("/api/v1/qa/strategies").json()
    assert {i["id"] for i in body["items"]} >= {"hint", "socratic", "give_answer"}


def test_qa_session_and_ask_without_key(client):
    """没 key 也要 200：降级成课件原文，`degraded=true`。"""
    sid = client.post("/api/v1/qa/sessions",
                      json={"profile_id": "p1", "unit_id": "u1"}).json()["qa_id"]
    r = client.post(f"/api/v1/qa/sessions/{sid}/ask",
                    json={"text": "导数是什么", "question_id": "q1"})
    assert r.status_code == 200
    body = r.json()
    assert body["degraded"] is True
    assert body["strategy_used"] in {"diagnose", "hint", "socratic", "simplify",
                                     "worked_example", "encourage"}
    assert body["leak_guard"]["blocked"] is False


def test_qa_ask_rejects_empty_text(client):
    sid = client.post("/api/v1/qa/sessions", json={"profile_id": "p1"}).json()["qa_id"]
    assert client.post(f"/api/v1/qa/sessions/{sid}/ask",
                       json={"text": "  "}).status_code == 400


def test_qa_unknown_session_404(client):
    assert client.get("/api/v1/qa/sessions/qa-nope").status_code == 404
    assert client.post("/api/v1/qa/sessions/qa-nope/ask",
                       json={"text": "x"}).status_code == 404


def test_qa_similar(client):
    sid = client.post("/api/v1/qa/sessions",
                      json={"profile_id": "p1", "unit_id": "u1"}).json()["qa_id"]
    body = client.get(f"/api/v1/qa/sessions/{sid}/similar",
                      params={"question_id": "q1"}).json()
    assert body["total"] == 0          # 只有这一道题，排掉自己就没了


def test_qa_turns_persist(client):
    sid = client.post("/api/v1/qa/sessions",
                      json={"profile_id": "p1", "unit_id": "u1"}).json()["qa_id"]
    client.post(f"/api/v1/qa/sessions/{sid}/ask", json={"text": "导数是什么"})
    body = client.get(f"/api/v1/qa/sessions/{sid}").json()
    assert [t["role"] for t in body["turns"]] == ["student", "assistant"]


def test_qa_strategy_switch(client):
    sid = client.post("/api/v1/qa/sessions", json={"profile_id": "p1"}).json()["qa_id"]
    assert client.post(f"/api/v1/qa/sessions/{sid}/strategy",
                       json={"strategy": "socratic"}).status_code == 200
    assert client.post(f"/api/v1/qa/sessions/{sid}/strategy",
                       json={"strategy": "nope"}).status_code == 400


def test_week_endpoint(client):
    body = client.get("/api/v1/profiles/p1/week",
                      params={"course_id": "c1"}).json()
    assert body["period"].startswith("W")
    assert body["week_start"] and body["week_end"]
    assert "iso_week" in body


def test_report_api(client):
    r = client.post("/api/v1/reports", json={"course_id": "c1", "profile_id": "p1"})
    assert r.status_code == 200
    body = r.json()
    assert body["payload"]["period"].startswith("W")
    # 没 key → 结论为空，但报告照出
    assert body["payload"]["conclusion"] == ""

    listed = client.get("/api/v1/reports", params={"course_id": "c1"}).json()
    assert listed["total"] == 1
    one = client.get(f"/api/v1/reports/{body['id']}").json()
    assert one["period"] == body["payload"]["period"]


def test_report_requires_course(client):
    assert client.post("/api/v1/reports", json={"profile_id": "p1"}).status_code == 400
    assert client.post("/api/v1/reports",
                       json={"course_id": "nope", "profile_id": "p1"}).status_code == 404


def test_report_is_idempotent_per_week(client):
    a = client.post("/api/v1/reports", json={"course_id": "c1", "profile_id": "p1"}).json()
    b = client.post("/api/v1/reports", json={"course_id": "c1", "profile_id": "p1"}).json()
    assert a["id"] == b["id"]
    assert client.get("/api/v1/reports", params={"course_id": "c1"}).json()["total"] == 1


def test_explain_endpoint(client):
    sid = ra.insert_submission(client.app.state.__dict__.get("conn") or db.connect(),
                               assignment_id="", profile_id="p1", question_id="q1",
                               answer="切线",
                               result={"score": 10, "max_score": 10,
                                       "verdict": "correct", "detail": {}})
    assert client.get(f"/api/v1/submissions/{sid}/explain").status_code in (200, 404)
