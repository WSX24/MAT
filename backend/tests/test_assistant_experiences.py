"""教学经验蒸馏（第四层记忆）+ 题源。

两组的共同点：**效果信号必须来自外部**。

* 经验库的效果来自 `submissions` 的得分变化，不是模型自评"我觉得有用"；
* 题源的效果来自 `verifiers`（`kp_exists` 等），不是"题看起来还行"。
"""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.modules.teaching_flow.classroom.agents.assistant import experiences as E  # noqa: E402
from backend.modules.teaching_flow.classroom.agents.assistant import sources  # noqa: E402
from backend.modules.teaching_flow.classroom.deck.store import make_deck_id  # noqa: E402
from backend.modules.teaching_flow.classroom.store import db, repo_assistant as ra  # noqa: E402


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("CLASSROOM_DB", str(tmp_path / "c.sqlite"))
    c = db.init_db()
    c.execute("INSERT INTO profiles(id,name,created_at) VALUES('p1','我','2026-01-01')")
    c.execute("INSERT INTO courses(id,title,source,created_at,updated_at)"
              " VALUES('c1','课','run','2026-01-01','2026-01-01')")
    c.execute("INSERT INTO units(id,course_id,chapter,title,order_index)"
              " VALUES('u1','c1','第1章','导数','1')")
    c.commit()
    yield c
    c.close()


def _seed_qa(conn, *, turns: int = 4, strategy: str = "socratic",
             student_text: str = "我记住了但一算就懵"):
    """造一段答疑对话。"""
    from backend.modules.teaching_flow.classroom.agents.assistant import kp_graph

    kp_graph.ensure_kp(conn, "derivative", course_id="c1", unit_id="u1")
    qa_id = ra.create_qa_session(conn, profile_id="p1", unit_id="u1")["id"]
    for i in range(turns):
        role = "student" if i % 2 == 0 else "assistant"
        ra.add_turn(conn, qa_id, role=role,
                    text=student_text if role == "student" else "你先算 f(1)",
                    strategy=strategy if role == "assistant" else "")
    conn.commit()
    return qa_id


_SEQ = {"n": 0}


def _seed_submissions(conn, *, when: str, correct: int, wrong: int, kp="derivative"):
    for i in range(correct + wrong):
        # 同一秒内多次调用会撞 id —— 加个自增序号（真实场景里 id 是 uuid）
        _SEQ["n"] += 1
        qid = f"q-{_SEQ['n']}"
        ra.insert_question(conn, {
            "id": qid, "type": "short", "stem": "题", "answer": "x",
            "rubric": [{"id": "p", "text": "x", "weight": 1.0, "aliases": []}],
            "kp": [kp], "difficulty": "medium", "score": 10,
        }, unit_id="u1", course_id="c1")
        ra.insert_submission(conn, assignment_id="", profile_id="p1", question_id=qid,
                             answer="a",
                             result={"score": 10 if i < correct else 0, "max_score": 10,
                                     "verdict": "correct" if i < correct else "wrong"})
        conn.execute("UPDATE submissions SET graded_at=? WHERE question_id=?", (when, qid))
    conn.commit()


# ===========================================================================
# Observer：困境归类
# ===========================================================================

def test_observe_detects_emotional_block():
    turns = [{"role": "student", "text": "太难了，我快崩溃了"}]
    assert E.observe(turns)["situation"] == "emotional_block"


def test_observe_detects_recite_not_apply():
    turns = [{"role": "student", "text": "公式我背了，但一算就错"}]
    assert E.observe(turns)["situation"] == "can_recite_not_apply"


def test_observe_detects_lost_prerequisite():
    turns = [{"role": "student", "text": "前面没学，听不懂"}]
    assert E.observe(turns)["situation"] == "lost_prerequisite"


def test_observe_returns_none_for_plain_question():
    """认不出就不归类 —— 错的经验比没有经验更糟。"""
    assert E.observe([{"role": "student", "text": "导数是什么"}]) is None


def test_observe_ignores_empty():
    assert E.observe([{"role": "student", "text": "  "}]) is None


def test_situation_text_is_stable():
    """同一类困境的文字必须稳定，否则检索失效。"""
    assert E._situation_text("skips_steps") == E._situation_text("skips_steps")
    assert E._situation_text("unknown-x") == "unknown-x"


# ===========================================================================
# Critic：效果信号来自 submissions
# ===========================================================================

def test_effect_uses_submissions_after_qa(conn):
    since = "2026-11-10T10:00:00"
    _seed_submissions(conn, when="2026-11-10T12:00:00", correct=2, wrong=0)
    effect = E.effect_of(conn, profile_id="p1", kp="derivative",
                         since=since, strategy="socratic")
    assert effect["samples"] == 2
    assert effect["after"] == 1.0
    assert effect["delta"] == 1.0          # 之前没数据 → before=0


def test_effect_zero_when_no_samples(conn):
    effect = E.effect_of(conn, profile_id="p1", kp="derivative",
                         since="2026-11-10T10:00:00", strategy="hint")
    assert effect["samples"] == 0
    assert effect["delta"] == 0.0


def test_effect_ignores_outside_window(conn):
    """答疑 30 小时之后的作答不算"这次讲法的效果"。"""
    _seed_submissions(conn, when="2026-11-12T00:00:00", correct=2, wrong=0)
    effect = E.effect_of(conn, profile_id="p1", kp="derivative",
                         since="2026-11-10T10:00:00", strategy="socratic")
    assert effect["samples"] == 0


def test_effect_ignores_other_kp(conn):
    _seed_submissions(conn, when="2026-11-10T12:00:00", correct=1, wrong=0, kp="other")
    effect = E.effect_of(conn, profile_id="p1", kp="derivative",
                         since="2026-11-10T10:00:00", strategy="socratic")
    assert effect["samples"] == 0


# ===========================================================================
# 蒸馏
# ===========================================================================

def test_distill_creates_experience(conn):
    qa_id = _seed_qa(conn)
    _seed_submissions(conn, when=_later(2), correct=2, wrong=0)
    exp = E.distill(conn, qa_id)
    conn.commit()

    assert exp is not None
    assert exp["strategy"] == "socratic"
    assert exp["kp"] == "derivative"
    assert "能背定义但不会代入" in exp["situation"]
    assert exp["outcome_delta"] == 1.0


def test_distill_skips_short_conversation(conn):
    qa_id = _seed_qa(conn, turns=2)
    assert E.distill(conn, qa_id) is None


def test_distill_skips_unrecognized_situation(conn):
    qa_id = _seed_qa(conn, student_text="导数是什么")
    _seed_submissions(conn, when=_later(2), correct=1, wrong=0)
    assert E.distill(conn, qa_id) is None


def test_distill_skips_without_effect_samples(conn):
    """不知道有没有用，就不记 —— 否则经验库全是噪声。"""
    qa_id = _seed_qa(conn)
    assert E.distill(conn, qa_id) is None


def test_distill_unknown_session(conn):
    assert E.distill(conn, "qa-nope") is None


def test_distill_upserts_same_experience(conn):
    """同一类困境反复遇到 → 累加证据、滑动平均，不新增行。"""
    for _ in range(2):
        qa_id = _seed_qa(conn)
        _seed_submissions(conn, when=_later(2), correct=2, wrong=0)
        E.distill(conn, qa_id)
        conn.commit()
    rows = ra.list_experiences(conn, kp="derivative")
    assert len(rows) == 1
    assert rows[0]["evidence_count"] == 2


def test_distill_pending_is_idempotent(conn):
    qa_id = _seed_qa(conn)
    _seed_submissions(conn, when=_later(2), correct=2, wrong=0)
    first = E.distill_pending(conn)
    conn.commit()
    second = E.distill_pending(conn)
    conn.commit()
    assert first["distilled"] == 1
    assert second["distilled"] == 0
    assert second["skipped"] == 1


# ===========================================================================
# 检索
# ===========================================================================

def test_retrieve_only_returns_effective(conn):
    ra.add_experience(conn, scope="kp", kp="derivative", situation="A",
                      strategy="hint", outcome_delta=0.3)
    ra.add_experience(conn, scope="kp", kp="derivative", situation="B",
                      strategy="hint", outcome_delta=-0.2)
    conn.commit()

    rows = E.retrieve(conn, kp="derivative")
    assert [r["situation"] for r in rows] == ["A"]


def test_retrieve_caps_at_max_inject(conn):
    for i in range(6):
        ra.add_experience(conn, scope="global", kp="derivative", situation=f"S{i}",
                          strategy="hint", outcome_delta=0.1 * (i + 1))
    conn.commit()
    assert len(E.retrieve(conn, kp="derivative")) <= E.MAX_INJECT


def test_digest_shape(conn):
    assert E.digest([]) == ""
    assert "socratic" in E.digest([{"situation": "能背不会用", "strategy": "socratic",
                                    "outcome_delta": 0.3}])


# ===========================================================================
# 题源：ImportedSource
# ===========================================================================

def test_imported_source_filters():
    items = [
        {"type": "choice", "kp": ["a"], "difficulty": "easy", "stem": "1"},
        {"type": "short", "kp": ["b"], "difficulty": "hard", "stem": "2"},
    ]
    src = sources.ImportedSource(items)
    out = asyncio.run(src.generate(unit_id="u1", kp=["a"], types=[], count=0))
    assert len(out) == 1 and out[0]["stem"] == "1"

    out = asyncio.run(src.generate(unit_id="u1", kp=[], types=["short"], count=0))
    assert len(out) == 1 and out[0]["stem"] == "2"

    out = asyncio.run(src.generate(unit_id="u1", kp=[], types=[], count=1))
    assert len(out) == 1


def test_imported_source_reads_json(tmp_path):
    path = tmp_path / "bank.json"
    path.write_text(json.dumps({"items": [{"type": "judge", "stem": "x",
                                           "answer_key": "对", "kp": ["a"]}]}),
                    encoding="utf-8")
    out = asyncio.run(sources.ImportedSource(path=path).generate(unit_id="u1"))
    assert len(out) == 1
    assert out[0]["source"] == "imported"


def test_imported_source_bad_file_is_empty(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert asyncio.run(sources.ImportedSource(path=bad).generate(unit_id="u1")) == []
    assert asyncio.run(sources.ImportedSource(path=tmp_path / "none.json")
                       .generate(unit_id="u1")) == []


# ===========================================================================
# 题源：DeckSource
# ===========================================================================

def _write_plan(root: Path, pptx: str, units: list[dict]) -> None:
    deck_id = make_deck_id(pptx)
    (root / deck_id).mkdir(parents=True, exist_ok=True)
    (root / deck_id / "plan.json").write_text(
        json.dumps({"units": units}, ensure_ascii=False), encoding="utf-8")


def test_deck_source_generates_alternating_judge(conn, tmp_path):
    pptx = "/x/a.pptx"
    _write_plan(tmp_path, pptx, [
        {"slide": 0, "kp": ["a1"], "summary": "每次只改变一个变量"},
        {"slide": 1, "kp": ["a2"], "summary": "自变量与因变量"},
        {"slide": 2, "kp": ["P04-page"], "summary": "页号派生不算"},   # 应被过滤
    ])
    conn.execute("UPDATE units SET pptx_path=? WHERE id='u1'", (pptx,))
    conn.commit()

    src = sources.DeckSource(deck_root=tmp_path).bind(conn)
    items = asyncio.run(src.generate(unit_id="u1", kp=[], types=["judge"], count=10))

    assert len(items) == 2                       # 页号派生的被过滤掉
    assert items[0]["answer_key"] == "对"
    assert items[1]["answer_key"] == "错"        # 正反交替
    assert all(i["source"] == "deck" for i in items)
    assert all(i["type"] == "judge" for i in items)


def test_deck_source_respects_kp_filter(conn, tmp_path):
    pptx = "/x/b.pptx"
    _write_plan(tmp_path, pptx, [
        {"slide": 0, "kp": ["a1"], "summary": "甲"},
        {"slide": 1, "kp": ["a2"], "summary": "乙"},
    ])
    conn.execute("UPDATE units SET pptx_path=? WHERE id='u1'", (pptx,))
    conn.commit()

    src = sources.DeckSource(deck_root=tmp_path).bind(conn)
    items = asyncio.run(src.generate(unit_id="u1", kp=["a2"], types=["judge"], count=10))
    assert len(items) == 1
    assert items[0]["kp"] == ["a2"]


def test_deck_source_without_plan_is_empty(conn):
    src = sources.DeckSource().bind(conn)
    assert asyncio.run(src.generate(unit_id="u1", kp=[], types=["judge"],
                                    count=5)) == []


def test_deck_source_only_judge_for_now(conn):
    src = sources.DeckSource().bind(conn)
    assert asyncio.run(src.generate(unit_id="u1", kp=[], types=["choice"],
                                    count=5)) == []


# ===========================================================================
# 题源：TeacherSource 只有协议
# ===========================================================================

def test_teacher_source_is_not_implemented():
    """出题不归助教 —— 这里只留协议，调用必须明确失败。"""
    with pytest.raises(NotImplementedError):
        asyncio.run(sources.TeacherSource().generate(
            unit_id="u1", kp=[], types=["choice"], count=1))


def test_question_source_protocol_is_satisfied():
    assert isinstance(sources.ImportedSource(), sources.QuestionSource)
    assert isinstance(sources.DeckSource(), sources.QuestionSource)


# ===========================================================================
# 落库
# ===========================================================================

def test_persist_adds_kp_nodes(conn, tmp_path):
    from backend.modules.teaching_flow.classroom.agents.assistant import kp_graph

    items = [{"type": "judge", "stem": "x", "answer_key": "对",
              "kp": ["new-kp"], "difficulty": "easy", "score": 2, "source": "deck"}]
    result = sources.persist(conn, items, unit_id="u1", course_id="c1")
    conn.commit()

    assert result["added"] == 1
    assert ra.get_question(conn, result["ids"][0]) is not None
    assert kp_graph.nodes_of_course(conn, "c1")[0]["id"] == "new-kp"


def test_persist_warns_without_kp(conn):
    items = [{"type": "judge", "stem": "x", "answer_key": "对",
              "difficulty": "easy", "score": 2}]
    result = sources.persist(conn, items, unit_id="u1", course_id="c1")
    assert result["warnings"]


def _later(hours: int) -> str:
    return (datetime.now() + timedelta(hours=hours)).isoformat(timespec="seconds")
