"""校验器（外部可判定信号）。

立场：每个 verifier 至少一个正例 + 一个反例。没有反例的校验器等于没有。
全部纯函数 / 查库，零 LLM、零网络（接口设计 §10.3）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.modules.teaching_flow.classroom.agents.assistant import verifiers as V  # noqa: E402
from backend.modules.teaching_flow.classroom.store import db  # noqa: E402


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("CLASSROOM_DB", str(tmp_path / "c.sqlite"))
    c = db.init_db()
    yield c
    c.close()


# ===========================================================================
# score_bounds
# ===========================================================================

def test_score_bounds_ok():
    assert V.score_bounds({"verdict": "correct", "score": 2, "max_score": 2}, {})["ok"]


def test_score_bounds_rejects_overflow():
    r = V.score_bounds({"verdict": "correct", "score": 3, "max_score": 2}, {})
    assert not r["ok"] and "越界" in r["why"]


def test_score_bounds_rejects_missing_score():
    assert not V.score_bounds({"verdict": "correct", "score": None, "max_score": 2}, {})["ok"]


def test_score_bounds_rejects_nan():
    assert not V.score_bounds({"verdict": "partial", "score": float("nan"),
                               "max_score": 2}, {})["ok"]


def test_score_bounds_allows_none_for_suspect():
    assert V.score_bounds({"verdict": "suspect", "score": None, "max_score": 2}, {})["ok"]
    assert not V.score_bounds({"verdict": "suspect", "score": 1, "max_score": 2}, {})["ok"]


def test_score_bounds_rejects_zero_max():
    assert not V.score_bounds({"verdict": "correct", "score": 0, "max_score": 0}, {})["ok"]


# ===========================================================================
# points_coverage
# ===========================================================================

def test_points_coverage_ok():
    q = {"rubric": [{"id": "p1"}, {"id": "p2"}]}
    sub = {"detail": {"points": [{"point_id": "p1"}, {"point_id": "p2"}]}}
    assert V.points_coverage(sub, {"question": q})["ok"]


def test_points_coverage_detects_missing():
    q = {"rubric": [{"id": "p1"}, {"id": "p2"}]}
    sub = {"detail": {"points": [{"point_id": "p1"}]}}
    r = V.points_coverage(sub, {"question": q})
    assert not r["ok"] and r["payload"]["missing"] == ["p2"]


def test_points_coverage_skips_without_rubric():
    assert V.points_coverage({}, {"question": {}})["ok"]


# ===========================================================================
# step_monotonic
# ===========================================================================

def test_step_monotonic_ok():
    sub = {"max_score": 10, "detail": {"steps": [
        {"status": "ok", "score": 2}, {"status": "ok", "score": 2}]}}
    assert V.step_monotonic(sub, {})["ok"]


def test_step_monotonic_rejects_overflow():
    sub = {"max_score": 2, "detail": {"steps": [
        {"status": "ok", "score": 6}, {"status": "ok", "score": 6}]}}
    assert not V.step_monotonic(sub, {})["ok"]


# ===========================================================================
# verdict_not_correct
# ===========================================================================

@pytest.mark.parametrize("verdict,expected", [
    ("correct", False), ("partial", True), ("wrong", True), ("suspect", False), ("", False),
])
def test_verdict_not_correct(verdict, expected):
    assert V.verdict_not_correct({"verdict": verdict}, {})["ok"] is expected


# ===========================================================================
# kp_exists（查库）
# ===========================================================================

def test_kp_exists_ok(conn):
    conn.execute("INSERT INTO kp_nodes(id, course_id, kind) VALUES('vocab','c1','semantic')")
    conn.commit()
    assert V.kp_exists({}, {"kp": ["vocab"], "conn": conn})["ok"]


def test_kp_exists_rejects_unknown(conn):
    r = V.kp_exists({}, {"kp": ["nope"], "conn": conn})
    assert not r["ok"] and "nope" in r["why"]


def test_kp_exists_rejects_empty():
    assert not V.kp_exists({}, {"kp": []})["ok"]


def test_kp_exists_accepts_json_string(conn):
    conn.execute("INSERT INTO kp_nodes(id, course_id, kind) VALUES('vocab','c1','semantic')")
    conn.commit()
    assert V.kp_exists({}, {"kp": '["vocab"]', "conn": conn})["ok"]


# ===========================================================================
# questions_available
# ===========================================================================

def test_questions_available_ok(conn):
    conn.execute("INSERT INTO questions(id, status, quality_flag) VALUES('q1','available','ok')")
    conn.commit()
    assert V.questions_available({}, {"question_ids": ["q1"], "conn": conn})["ok"]


def test_questions_available_rejects_suspect(conn):
    conn.execute("INSERT INTO questions(id, status, quality_flag) VALUES('q1','available','suspect')")
    conn.commit()
    assert not V.questions_available({}, {"question_ids": ["q1"], "conn": conn})["ok"]


def test_questions_available_rejects_empty():
    assert not V.questions_available({}, {"question_ids": []})["ok"]


# ===========================================================================
# evidence_sufficient
# ===========================================================================

def test_evidence_sufficient():
    assert V.evidence_sufficient({}, {"need": 2, "evidence_count": 2})["ok"]
    assert not V.evidence_sufficient({}, {"need": 2, "evidence_count": 1})["ok"]


# ===========================================================================
# no_answer_leak
# ===========================================================================

def test_no_answer_leak_blocks():
    q = {"answer": "y=-1"}
    r = V.no_answer_leak({"strategy": "hint", "text": "所以答案是 y=-1"}, {"question": q})
    assert not r["ok"]


def test_no_answer_leak_allows_guidance():
    q = {"answer": "y=-1"}
    assert V.no_answer_leak({"strategy": "socratic",
                             "text": "导数为 0 时切线是什么方向？"},
                            {"question": q})["ok"]


def test_no_answer_leak_allows_give_answer_strategy():
    q = {"answer": "y=-1"}
    assert V.no_answer_leak({"strategy": "give_answer", "text": "y=-1"},
                            {"question": q})["ok"]


# ===========================================================================
# on_topic
# ===========================================================================

def test_on_topic():
    assert V.on_topic({"text": "我们在讲词汇的用法"}, {"anchors": ["词汇"]})["ok"]
    assert not V.on_topic({"text": "今天天气不错"}, {"anchors": ["词汇"]})["ok"]
    assert not V.on_topic({"text": "  "}, {"anchors": ["词汇"]})["ok"]


# ===========================================================================
# run_verifiers
# ===========================================================================

def test_run_verifiers_reports_all_failures_not_short_circuit():
    """一次报全所有失败 —— 否则修一个跑一次，来回猜。"""
    q = {"rubric": [{"id": "p1"}]}
    r = V.run_verifiers(("score_bounds", "points_coverage"), 
                        {"verdict": "correct", "score": 99, "max_score": 2},
                        {"question": q})
    assert r["ok"] is False
    assert set(r["failed"]) == {"score_bounds", "points_coverage"}
    assert len(r["results"]) == 2


def test_run_verifiers_unknown_name_fails_loudly():
    r = V.run_verifiers(("nope",), {}, {})
    assert not r["ok"] and r["failed"] == ["nope"]


def test_run_verifiers_swallows_exceptions():
    """校验器自己崩了也要给结论，不能 500。"""
    def boom(subject, state):
        raise RuntimeError("炸了")

    V.VERIFIERS["__boom__"] = boom
    try:
        r = V.run_verifiers(("__boom__",), {}, {})
        assert not r["ok"] and "炸了" in r["results"][0]["why"]
    finally:
        V.VERIFIERS.pop("__boom__", None)


def test_run_default_sets_are_registered():
    for kind, names in V.DEFAULT_SETS.items():
        for name in names:
            assert name in V.VERIFIERS, f"{kind} 引用了未注册的 {name}"
