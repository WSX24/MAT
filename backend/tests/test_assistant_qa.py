"""答疑策略枚举 + leak_guard + 降级。

这一组守的是**产品红线**：助教默认不给答案。
红线的实现方式是确定性检查（`no_answer_leak`），不是提示词 —— 所以可测。
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.modules.teaching_flow.classroom.agents.assistant import qa, strategies  # noqa: E402
from backend.modules.teaching_flow.classroom.store import db  # noqa: E402


class ScriptedLLM:
    """按脚本返回文本的假模型。

    比 MagicMock 好在：它是**真的按顺序消费**，能测出"第二次调用拿到第二段"，
    而 MagicMock 永远返回同一个值 —— 那测不出重写逻辑。
    """

    def __init__(self, replies: list[str] | None = None, *, raises: bool = False):
        self.replies = list(replies or [])
        self.raises = raises
        self.calls: list[dict] = []

    async def chat(self, messages, *, json_mode=False, **kwargs):
        self.calls.append({"messages": messages, "json_mode": json_mode, **kwargs})
        if self.raises:
            raise RuntimeError("服务不可用")
        if not self.replies:
            return ""
        return self.replies.pop(0)


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("CLASSROOM_DB", str(tmp_path / "c.sqlite"))
    c = db.init_db()
    c.execute("INSERT INTO profiles(id,name,created_at) VALUES('p1','我','2026-01-01')")
    c.execute("INSERT INTO courses(id,title,source,created_at,updated_at)"
              " VALUES('c1','测试课','run','2026-01-01','2026-01-01')")
    c.execute("INSERT INTO units(id,course_id,chapter,title,order_index)"
              " VALUES('u1','c1','第1章','导数','1')")
    c.commit()
    yield c
    c.close()


def _question(conn, *, qid="q1", answer="y=-1", kp="derivative"):
    from backend.modules.teaching_flow.classroom.store import repo_assistant as ra

    ra.insert_question(conn, {
        "id": qid, "type": "short", "stem": "求切线方程", "answer": answer,
        "rubric": [{"id": "p1", "text": "切线", "weight": 1.0, "aliases": []}],
        "kp": [kp], "difficulty": "medium", "score": 10,
    }, unit_id="u1", course_id="c1")
    conn.commit()
    return qid


# ===========================================================================
# 策略枚举
# ===========================================================================

def test_all_strategies_documented():
    for key, meta in strategies.STRATEGIES.items():
        assert meta.get("name") and meta.get("when") and meta.get("risk"), key


def test_give_answer_blocked_by_default():
    """一次都没作答过 → 不给答案（否则就是代做）。"""
    assert "give_answer" not in strategies.allowed_strategies({"attempts": 0})


def test_give_answer_needs_attempts_and_request():
    ok = {"attempts": 3, "asked_for_answer": True}
    assert "give_answer" in strategies.allowed_strategies(ok)
    # 只试过没要求 → 不给
    assert "give_answer" not in strategies.allowed_strategies(
        {"attempts": 3, "asked_for_answer": False})
    # 只要求没试过 → 也不给
    assert "give_answer" not in strategies.allowed_strategies(
        {"attempts": 1, "asked_for_answer": True})


def test_hint_removed_after_two_wrong():
    """同一招连用两次就没用了 —— 第三次必须换（§9.3 D-a）。"""
    assert "hint" in strategies.allowed_strategies({"wrong_streak": 1})
    assert "hint" not in strategies.allowed_strategies({"wrong_streak": 2})


def test_negative_emotion_prioritizes_encourage():
    allowed = strategies.allowed_strategies({"negative_emotion": True})
    assert allowed[0] == "encourage"


def test_pick_strategy_respects_request_when_allowed():
    assert strategies.pick_strategy({"attempts": 0}, requested="socratic") == "socratic"


def test_pick_strategy_ignores_forbidden_request():
    """请求一个被禁的策略（给答案）→ 回落到允许的，不报错。"""
    chosen = strategies.pick_strategy({"attempts": 0}, requested="give_answer")
    assert chosen != "give_answer"
    assert chosen in strategies.allowed_strategies({"attempts": 0})


def test_as_list_shape():
    items = strategies.as_list()
    assert len(items) == len(strategies.STRATEGIES)
    assert all({"id", "name", "when", "risk"} <= set(i) for i in items)


# ===========================================================================
# 情绪 / 索要答案的识别
# ===========================================================================

@pytest.mark.parametrize("text", ["我不会", "太难了", "有点崩溃", "听不懂"])
def test_detect_emotion_positive(text):
    assert qa.detect_emotion(text) is True


@pytest.mark.parametrize("text", ["导数是什么", "帮我讲讲这一步"])
def test_detect_emotion_negative(text):
    assert qa.detect_emotion(text) is False


def test_detect_ask_for_answer():
    assert qa.detect_ask_for_answer("直接告诉我答案") is True
    assert qa.detect_ask_for_answer("为什么要这样算") is False


# ===========================================================================
# ask：正常 / 降级 / 泄漏拦截
# ===========================================================================

def _session(conn, **kw):
    from backend.modules.teaching_flow.classroom.store import repo_assistant as ra

    return ra.create_qa_session(conn, profile_id="p1", unit_id="u1", **kw)["id"]


def test_ask_happy_path(conn):
    qid = _question(conn)
    qa_id = _session(conn)
    llm = ScriptedLLM(["这一步要算的是切线的斜率，你先想想导数为 0 意味着什么。"])

    out = asyncio.run(qa.ask(conn, qa_id, "为什么是 y=-1", llm=llm,
                             question_id=qid))
    conn.commit()
    assert out["degraded"] is False
    assert out["leak_guard"]["blocked"] is False
    assert out["strategy_used"] in strategies.STRATEGIES
    assert "斜率" in out["answer"]

    turns = __import__("backend.modules.teaching_flow.classroom.store.repo_assistant", fromlist=["x"]).list_turns(conn, qa_id)
    assert [t["role"] for t in turns] == ["student", "assistant"]


def test_ask_blocks_answer_leak_and_rewrites(conn):
    qid = _question(conn, answer="y=-1")
    qa_id = _session(conn)
    # 第一次泄漏，第二次（重写）不泄漏
    llm = ScriptedLLM(["所以答案就是 y=-1。",
                       "你先算 f(1) 是多少？算出来就知道这条线怎么走了。"])

    out = asyncio.run(qa.ask(conn, qa_id, "答案是多少", llm=llm, question_id=qid))
    conn.commit()
    assert out["leak_guard"]["blocked"] is True
    assert out["leak_guard"]["rewritten"] is True
    assert "y=-1" not in out["answer"]
    assert len(llm.calls) == 2


def test_ask_leak_still_leaks_after_rewrite_uses_fallback(conn):
    qid = _question(conn, answer="y=-1")
    qa_id = _session(conn)
    llm = ScriptedLLM(["答案是 y=-1", "还是 y=-1"])

    out = asyncio.run(qa.ask(conn, qa_id, "答案", llm=llm, question_id=qid))
    conn.commit()
    assert out["leak_guard"]["blocked"] is True
    assert out["leak_guard"]["rewritten"] is False
    assert "y=-1" not in out["answer"]


def test_ask_give_answer_strategy_allows_answer(conn):
    qid = _question(conn, answer="y=-1")
    qa_id = _session(conn)
    # 先制造"作答两次且要求答案"的状态
    from backend.modules.teaching_flow.classroom.store import repo_assistant as ra

    for i in range(2):
        ra.insert_submission(conn, assignment_id="", profile_id="p1",
                             question_id=qid, answer="x",
                             result={"score": 0, "max_score": 10, "verdict": "wrong"})
    conn.commit()
    llm = ScriptedLLM(["答案是 y=-1。"])

    out = asyncio.run(qa.ask(conn, qa_id, "直接告诉我答案", llm=llm,
                             question_id=qid, strategy="give_answer"))
    conn.commit()
    assert out["strategy_used"] == "give_answer"
    assert out["leak_guard"]["blocked"] is False
    assert "y=-1" in out["answer"]


def test_ask_without_llm_degrades_to_context(conn):
    """没有模型：返回课件原文并说明降级，**不 500**。"""
    qid = _question(conn)
    qa_id = _session(conn)

    out = asyncio.run(qa.ask(conn, qa_id, "这是什么", llm=None, question_id=qid))
    conn.commit()
    assert out["degraded"] is True
    assert out["answer"]


def test_ask_with_failing_llm_degrades(conn):
    qid = _question(conn)
    qa_id = _session(conn)
    llm = ScriptedLLM(raises=True)

    out = asyncio.run(qa.ask(conn, qa_id, "这是什么", llm=llm, question_id=qid))
    conn.commit()
    assert out["degraded"] is True


def test_ask_cot_splits_reasoning(conn):
    qid = _question(conn)
    qa_id = _session(conn)
    llm = ScriptedLLM(['{"reasoning": "先求导\\n再代值", "answer": "你自己算一下"}'])

    out = asyncio.run(qa.ask(conn, qa_id, "怎么算", llm=llm, question_id=qid,
                             want_cot=True))
    conn.commit()
    assert out["reasoning"] == "先求导\n再代值"
    assert out["answer"] == "你自己算一下"


def test_ask_cot_bad_json_falls_back_to_answer(conn):
    qid = _question(conn)
    qa_id = _session(conn)
    llm = ScriptedLLM(["这不是 JSON"])

    out = asyncio.run(qa.ask(conn, qa_id, "怎么算", llm=llm, question_id=qid,
                             want_cot=True))
    conn.commit()
    assert out["answer"] == "这不是 JSON"
    assert out["reasoning"] == ""


def test_ask_unknown_session(conn):
    out = asyncio.run(qa.ask(conn, "qa-nope", "x", llm=ScriptedLLM(["y"])))
    assert out.get("error") == "not_found"


def test_ask_multi_turn_keeps_history(conn):
    """Q-06：第二轮要把第一轮带进上下文。"""
    qid = _question(conn)
    qa_id = _session(conn)
    llm = ScriptedLLM(["第一次回答", "第二次回答"])

    asyncio.run(qa.ask(conn, qa_id, "第一个问题", llm=llm, question_id=qid))
    conn.commit()
    asyncio.run(qa.ask(conn, qa_id, "那如果换个数字呢", llm=llm, question_id=qid))
    conn.commit()

    second_prompt = str(llm.calls[1]["messages"])
    assert "第一个问题" in second_prompt


def test_ask_prompt_includes_question_context(conn):
    """传了 `question_id`，prompt 里就必须有题干与上次错点。

    实测过的真 bug：不带题干时模型会反问"你说的是哪一道" ——
    我们明明知道是哪一道，这是产品层面的失败，不是模型的问题。
    """
    from backend.modules.teaching_flow.classroom.store import repo_assistant as ra

    qid = _question(conn, qid="q1", kp="derivative")
    ra.insert_submission(conn, assignment_id="", profile_id="p1", question_id=qid,
                         answer="y=x",
                         result={"score": 0, "max_score": 10, "verdict": "wrong",
                                 "detail": {"points": [
                                     {"point_id": "p1", "hit": False,
                                      "text": "切线斜率"}]}})
    conn.commit()
    qa_id = _session(conn)
    llm = ScriptedLLM(["先看上次错在哪一步。"])

    asyncio.run(qa.ask(conn, qa_id, "这题为什么错", llm=llm, question_id=qid))
    conn.commit()

    prompt = str(llm.calls[0])
    assert "求切线方程" in prompt        # 题干
    assert "y=x" in prompt               # 上次作答
    assert "切线斜率" in prompt          # 没拿到的要点


# ===========================================================================
# Q-05 同类题
# ===========================================================================

def test_similar_questions_excludes_self_and_suspect(conn):
    from backend.modules.teaching_flow.classroom.store import repo_assistant as ra

    base = _question(conn, qid="q1", kp="derivative")
    _question(conn, qid="q2", kp="derivative")
    _question(conn, qid="q3", kp="derivative")
    ra.set_quality(conn, "q3", flag="suspect", note="错题")
    conn.commit()

    rows = qa.similar_questions(conn, question_id=base, limit=5)
    ids = {r["id"] for r in rows}
    assert "q1" not in ids          # 不含自己
    assert "q3" not in ids          # 不含存疑题
    assert "q2" in ids


def test_similar_questions_empty_is_fine(conn):
    base = _question(conn, qid="q1", kp="nothing-else")
    assert qa.similar_questions(conn, question_id=base, limit=3) == []


# ===========================================================================
# 可解释性
# ===========================================================================

def test_explain_verdict(conn):
    from backend.modules.teaching_flow.classroom.store import repo_assistant as ra

    qid = _question(conn)
    sid = ra.insert_submission(conn, assignment_id="", profile_id="p1",
                               question_id=qid, answer="切线",
                               result={"score": 10, "max_score": 10,
                                       "verdict": "correct",
                                       "detail": {"points": [{"point_id": "p1",
                                                              "hit": True}]}})
    conn.commit()
    body = qa.explain_verdict(conn, sid)
    assert body["ok"] and body["verdict"] == "correct"
    assert body["points"][0]["hit"] is True


def test_explain_unknown_submission(conn):
    assert qa.explain_verdict(conn, "sub-nope")["ok"] is False
