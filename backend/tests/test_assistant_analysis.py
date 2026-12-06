"""概念图 + BKT + 学周（全部确定性）。

这一组用例的价值：它们能证明"薄弱点不是 LLM 算的"。
如果哪天有人把 `bkt_update` 换成一次模型调用，这里会立刻红。
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.modules.teaching_flow.classroom.agents.assistant import analysis as A  # noqa: E402
from backend.modules.teaching_flow.classroom.agents.assistant import kp_graph as G  # noqa: E402
from backend.modules.teaching_flow.classroom.deck.store import make_deck_id  # noqa: E402
from backend.modules.teaching_flow.classroom.store import db  # noqa: E402


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("CLASSROOM_DB", str(tmp_path / "c.sqlite"))
    c = db.init_db()
    yield c
    c.close()


# ===========================================================================
# is_semantic：页号派生 kp 的过滤
# ===========================================================================

@pytest.mark.parametrize("kp,expected", [
    ("pack-usage", True),
    ("four-steps", True),
    ("导数", True),
    ("P01", False),
    ("P04-1pack用法讲解-2", False),
    ("P12-xxx", False),
    ("", False),
])
def test_is_semantic(kp, expected):
    assert G.is_semantic(kp) is expected


def test_kp_kind():
    assert G.kp_kind("vocab") == "semantic"
    assert G.kp_kind("P04-x") == "page_derived"


# ===========================================================================
# 概念图
# ===========================================================================

def _write_plan(root: Path, pptx: str, units: list[dict]) -> str:
    deck_id = make_deck_id(pptx)
    (root / deck_id).mkdir(parents=True, exist_ok=True)
    (root / deck_id / "plan.json").write_text(
        json.dumps({"units": units}, ensure_ascii=False), encoding="utf-8")
    return deck_id


def test_rebuild_builds_nodes_and_prereq_edges(conn, tmp_path):
    pptx = "/x/a.pptx"
    _write_plan(tmp_path, pptx, [
        {"slide": 0, "kp": ["course-intro"], "summary": "课程介绍"},
        {"slide": 1, "kp": ["variable-def"], "summary": "变量的定义"},
        {"slide": 2, "kp": ["single-variable"], "summary": "单一变量"},
    ])
    units = [{"id": "u1", "course_id": "c1", "chapter": "第1章",
              "pptx_path": pptx, "order_index": 1}]
    r = G.rebuild(conn, course_id="c1", units=units, deck_root=tmp_path)
    conn.commit()

    assert r["nodes"] == 3
    assert r["semantic"] == 3
    assert r["page_derived"] == 0
    assert r["edges"] == 2
    assert G.prereq_chain(conn, "single-variable") == ["variable-def", "course-intro"]


def test_rebuild_separates_page_derived(conn, tmp_path):
    pptx = "/x/b.pptx"
    _write_plan(tmp_path, pptx, [
        {"slide": 0, "kp": ["vocab"], "summary": "词汇"},
        {"slide": 1, "kp": ["P04-1pack用法-2"], "summary": "页号派生"},
    ])
    units = [{"id": "u1", "course_id": "c1", "pptx_path": pptx, "order_index": 1}]
    r = G.rebuild(conn, course_id="c1", units=units, deck_root=tmp_path)
    conn.commit()

    assert r["semantic"] == 1
    assert r["page_derived"] == 1
    # 语义 kp 只返回 semantic
    assert G.semantic_kps(conn, "u1") == ["vocab"]


def test_rebuild_is_idempotent(conn, tmp_path):
    pptx = "/x/c.pptx"
    _write_plan(tmp_path, pptx, [{"slide": 0, "kp": ["a1"], "summary": ""},
                                 {"slide": 1, "kp": ["a2"], "summary": ""}])
    units = [{"id": "u1", "course_id": "c1", "pptx_path": pptx, "order_index": 1}]
    first = G.rebuild(conn, course_id="c1", units=units, deck_root=tmp_path)
    conn.commit()
    second = G.rebuild(conn, course_id="c1", units=units, deck_root=tmp_path)
    conn.commit()
    assert first == second
    assert len(G.nodes_of_course(conn, "c1")) == 2


def test_rebuild_without_plan_does_not_wipe(conn):
    """一个 plan.json 都没读到时不删库 —— 否则手工建的节点会被抹掉。"""
    G.ensure_kp(conn, "manual-kp", course_id="c1", unit_id="u1")
    conn.commit()
    r = G.rebuild(conn, course_id="c1",
                  units=[{"id": "u1", "course_id": "c1", "pptx_path": ""}])
    conn.commit()
    assert r["skipped"] is True
    assert [n["id"] for n in G.nodes_of_course(conn, "c1")] == ["manual-kp"]


def test_prereq_chain_handles_cycle(conn):
    """坏图不能把溯源卡死。"""
    for kp in ("a", "b", "c"):
        G.ensure_kp(conn, kp, course_id="c1")
    for src, dst in (("a", "b"), ("b", "c"), ("c", "a")):
        conn.execute("INSERT INTO kp_edges(src_kp, dst_kp, kind) VALUES(?,?,?)",
                     (src, dst, "prerequisite"))
    conn.commit()
    chain = G.prereq_chain(conn, "a", depth=10)
    assert set(chain) == {"b", "c"}
    assert len(chain) == 2


def test_prereq_chain_respects_depth(conn):
    for kp in ("k1", "k2", "k3", "k4"):
        G.ensure_kp(conn, kp, course_id="c1")
    for src, dst in (("k1", "k2"), ("k2", "k3"), ("k3", "k4")):
        conn.execute("INSERT INTO kp_edges(src_kp, dst_kp, kind) VALUES(?,?,?)",
                     (src, dst, "prerequisite"))
    conn.commit()
    assert G.prereq_chain(conn, "k4", depth=2) == ["k3", "k2"]
    assert len(G.prereq_chain(conn, "k4", depth=1)) == 1


# ===========================================================================
# BKT
# ===========================================================================

def test_bkt_is_deterministic():
    assert A.bkt_update(0.3, True) == A.bkt_update(0.3, True)


def test_bkt_correct_raises_wrong_lowers():
    base = 0.5
    assert A.bkt_update(base, True) > base
    assert A.bkt_update(base, False) < base


def test_bkt_stays_in_range():
    p = 0.5
    for _ in range(50):
        p = A.bkt_update(p, True)
    assert 0 < p < 1
    for _ in range(50):
        p = A.bkt_update(p, False)
    assert 0 < p < 1


def test_bkt_clamps_extremes():
    assert 0 < A.bkt_update(0.0, True) < 1
    assert 0 < A.bkt_update(1.0, False) < 1


def test_bkt_handles_garbage_prior():
    assert 0 < A.bkt_update(None, True) < 1      # type: ignore[arg-type]


@pytest.mark.parametrize("p,level", [
    (0.1, "weak"), (0.39, "weak"), (0.40, "normal"), (0.74, "normal"),
    (0.75, "strong"), (0.99, "strong"),
])
def test_level_thresholds(p, level):
    assert A.level_of(p) == level


# ===========================================================================
# 学周
# ===========================================================================

def test_learning_week_first_day():
    r = A.learning_week("2026-11-02T10:00:00", date(2026, 11, 2))
    assert r == {"n": 1, "period": "W01",
                 "week_start": "2026-11-02", "week_end": "2026-11-08"}


def test_learning_week_third_week():
    r = A.learning_week("2026-11-02", date(2026, 11, 19))
    assert r["period"] == "W03"
    assert r["week_start"] == "2026-11-16"
    assert r["week_end"] == "2026-11-22"


def test_learning_week_clamps_clock_skew():
    """today < created（时钟错乱）→ clamp 到第 1 周，不抛。"""
    r = A.learning_week("2026-11-02", date(2026, 10, 1))
    assert r["n"] == 1


def test_learning_week_survives_garbage():
    assert A.learning_week("", date(2026, 11, 2))["n"] == 1


def test_iso_week():
    assert A.iso_week(date(2026, 11, 19)) == "2026-W47"
    # ISO 的反直觉之处：2027-01-01 属于 2026-W53（第 1 周 = 含 1 月 4 日那周）
    assert A.iso_week(date(2027, 1, 1)) == "2026-W53"


# ===========================================================================
# 错题 / 薄弱点
# ===========================================================================

def _seed(conn, rows):
    conn.execute("INSERT INTO profiles(id,name,created_at) VALUES('p1','我','2026-01-01')")
    for kp in {r[1] for r in rows}:
        G.ensure_kp(conn, kp, course_id="c1", unit_id="u1")
    for i, (verdict, kp, ts) in enumerate(rows):
        qid = f"q{i}"
        conn.execute(
            "INSERT INTO questions(id, unit_id, type, stem, kp, score, status, created_at)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (qid, "u1", "short", "题干", json.dumps([kp], ensure_ascii=False),
             10, "available", ts))
        conn.execute(
            "INSERT INTO submissions(id, profile_id, question_id, verdict, score,"
            " max_score, graded_at) VALUES(?,?,?,?,?,?,?)",
            (f"s{i}", "p1", qid, verdict, 0, 10, ts))
    conn.commit()
    return [f"q{i}" for i in range(len(rows))]


def test_record_mistake_only_for_non_correct(conn):
    qids = _seed(conn, [("correct", "a", "2026-11-01T10:00:00"),
                        ("partial", "a", "2026-11-02T10:00:00"),
                        ("wrong", "a", "2026-11-03T10:00:00")])
    for i, verdict in enumerate(("correct", "partial", "wrong")):
        q = dict(conn.execute("SELECT * FROM questions WHERE id=?", (qids[i],)).fetchone())
        A.record_mistake(conn, "p1", q, {"verdict": verdict})
    conn.commit()
    rows = A.list_mistakes(conn, "p1")
    assert {r["question_id"] for r in rows} == {qids[1], qids[2]}


def test_mistake_accumulates_and_reopens(conn):
    qids = _seed(conn, [("wrong", "a", "2026-11-01T10:00:00")])
    q = dict(conn.execute("SELECT * FROM questions WHERE id=?", (qids[0],)).fetchone())
    A.record_mistake(conn, "p1", q, {"verdict": "wrong"})
    A.record_mistake(conn, "p1", q, {"verdict": "wrong"})
    conn.commit()
    row = A.list_mistakes(conn, "p1")[0]
    assert row["wrong_times"] == 2
    assert row["status"] == "open"


def test_recompute_weak_points_is_idempotent(conn):
    _seed(conn, [("wrong", "a", "2026-11-01T10:00:00"),
                 ("correct", "a", "2026-11-02T10:00:00"),
                 ("correct", "b", "2026-11-03T10:00:00")])
    first = A.recompute_weak_points(conn, "p1")
    second = A.recompute_weak_points(conn, "p1")
    assert first == second
    assert {w["kp"] for w in first} == {"a", "b"}


def test_recompute_skips_suspect(conn):
    _seed(conn, [("suspect", "a", "2026-11-01T10:00:00")])
    assert A.recompute_weak_points(conn, "p1") == []


def test_recompute_empty_history(conn):
    conn.execute("INSERT INTO profiles(id,name,created_at) VALUES('p1','我','2026-01-01')")
    conn.commit()
    assert A.recompute_weak_points(conn, "p1") == []


def test_recompute_ignores_page_derived_kp(conn):
    """页号派生 kp 不进薄弱点 —— 否则 BKT 给一次性标签建状态，永远学不出东西。"""
    _seed(conn, [("wrong", "P04-x", "2026-11-01T10:00:00")])
    assert A.recompute_weak_points(conn, "p1") == []


def test_weak_points_sorted_worst_first(conn):
    _seed(conn, [("correct", "good", "2026-11-01T10:00:00"),
                 ("wrong", "bad", "2026-11-02T10:00:00")])
    rows = A.recompute_weak_points(conn, "p1")
    assert rows[0]["kp"] == "bad"
    assert rows[0]["level"] == "weak"


# ===========================================================================
# ability / 溯源
# ===========================================================================

def test_ability_prefers_profile_field(conn):
    conn.execute("INSERT INTO profiles(id,name,created_at,ability) VALUES('p1','我','2026-01-01','advanced')")
    conn.commit()
    assert A.ability_of(conn, "p1") == "advanced"


def test_ability_cold_start_is_basic(conn):
    conn.execute("INSERT INTO profiles(id,name,created_at) VALUES('p1','我','2026-01-01')")
    conn.commit()
    assert A.ability_of(conn, "p1") == "basic"


def test_trace_finds_weakest_prereq(conn):
    _seed(conn, [("wrong", "pre", "2026-11-01T10:00:00"),
                 ("correct", "post", "2026-11-02T10:00:00")])
    conn.execute("INSERT INTO kp_edges(src_kp, dst_kp, kind) VALUES('pre','post','prerequisite')")
    qid = "q1"   # post 那道题
    conn.commit()
    A.recompute_weak_points(conn, "p1")
    r = A.trace_root_cause(conn, "p1", qid)
    assert r["ok"] is True
    assert r["root_cause"] == "pre"
    assert r["cold_start"] is False


def test_trace_cold_start_when_nothing_practiced(conn):
    _seed(conn, [("correct", "post", "2026-11-01T10:00:00")])
    conn.execute("INSERT INTO kp_edges(src_kp, dst_kp, kind) VALUES('pre','post','prerequisite')")
    conn.commit()
    A.recompute_weak_points(conn, "p1")
    # 把 post 的薄弱点删掉，模拟"只练过后置、没练过前置"
    conn.execute("DELETE FROM weak_points")
    conn.commit()
    r = A.trace_root_cause(conn, "p1", "q0")
    assert r["cold_start"] is True


def test_trace_unknown_question(conn):
    assert A.trace_root_cause(conn, "p1", "nope")["ok"] is False
