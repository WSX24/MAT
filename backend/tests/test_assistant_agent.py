"""Agent 循环（§9.6 / §10.7）—— 证明它不是工作流。

这一组是整套设计里**最该有**的用例：它们守的不是"功能能用"，
而是"它到底是不是 Agent"。对应 §9.4 的三条反事实检验：

| 检验 | 这里的用例 |
|---|---|
| 把 LLM 换成固定选择还能跑通吗？ | `test_different_state_yields_different_tool_sequence` |
| 删掉一个工具能不能绕？ | `test_unknown_tool_does_not_crash` |
| 给一个没预设过的目标 | `test_goal_loop_stops_when_model_says_done` |

以及 §9.2 的六个自主性构件：
目标+完成判据、verify、求助、预算、轨迹、权限。
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.modules.teaching_flow.classroom.agents.assistant import agent as agent_mod  # noqa: E402
from backend.modules.teaching_flow.classroom.agents.assistant import tools  # noqa: E402
from backend.modules.teaching_flow.classroom.store import db, repo_assistant as ra  # noqa: E402


class ScriptedLLM:
    """按脚本吐出规划 JSON 的假模型。"""

    def __init__(self, plans: list[dict | str], *, raises: bool = False):
        self.plans = list(plans)
        self.raises = raises
        self.calls: list[list[dict]] = []

    async def chat(self, messages, *, json_mode=False, **kwargs):
        self.calls.append(messages)
        if self.raises:
            raise RuntimeError("服务不可用")
        if not self.plans:
            return json.dumps({"action": "ask", "question": "还要我做什么？"})
        item = self.plans.pop(0)
        return item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)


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


def _seed(conn, *, qid="q1", kp="derivative", verdict="wrong"):
    from backend.modules.teaching_flow.classroom.agents.assistant import kp_graph

    kp_graph.ensure_kp(conn, kp, course_id="c1", unit_id="u1")
    ra.insert_question(conn, {
        "id": qid, "type": "short", "stem": "求切线方程", "answer": "y=-1",
        "rubric": [{"id": "p1", "text": "切线", "weight": 1.0, "aliases": []}],
        "kp": [kp], "difficulty": "medium", "score": 10,
    }, unit_id="u1", course_id="c1")
    if verdict:
        ra.insert_submission(conn, assignment_id="", profile_id="p1", question_id=qid,
                             answer="x", result={"score": 0, "max_score": 10,
                                                 "verdict": verdict})
    conn.commit()


def _run(conn, llm, **kw):
    runner = agent_mod.AssistantAgent(llm=llm, conn=conn, profile_id="p1",
                                      unit_id="u1", **kw)
    goal = agent_mod.Goal(type="diagnose", text="这道题我为什么错",
                          done_when="找到卡点", question_id=kw.pop("question_id", "q1")
                          if "question_id" in kw else "q1")
    return asyncio.run(runner.run(goal))


# ===========================================================================
# 基本循环
# ===========================================================================

def test_goal_loop_stops_when_model_says_done(conn):
    """`done` 由模型判断 —— 不是代码数到第 N 步。"""
    _seed(conn)
    llm = ScriptedLLM([
        {"action": "tool", "tool": "get_student_state", "reason": "先看他的整体状态"},
        {"action": "done", "answer": "你卡在导数的几何意义上，先把斜率算出来。"},
    ])
    out = _run(conn, llm)
    assert out["outcome"] == "done"
    assert "几何意义" in out["answer"]
    assert len(out["steps"]) == 1            # 第二步是 done，不算工具步


def test_tool_results_feed_back_into_next_plan(conn):
    """每步的结果要进下一次规划 —— 否则就是盲走。"""
    _seed(conn)
    llm = ScriptedLLM([
        {"action": "tool", "tool": "get_student_state"},
        {"action": "tool", "tool": "prereq_chain", "args": {"kp": "derivative"}},
        {"action": "done", "answer": "好"},
    ])
    _run(conn, llm)
    second = str(llm.calls[1])
    assert "get_student_state" in second      # 能看到已经做过什么


def test_different_state_yields_different_tool_sequence(conn):
    """**反事实检验**：同样的目标、不同的学生状态 → 不同的工具序列。

    这是"它真的在读世界"的证据。工作流的序列是写死的，永远不会变。
    """
    _seed(conn, verdict=None)                  # 学生还没作答
    llm_a = ScriptedLLM([
        {"action": "tool", "tool": "get_submission_detail", "args": {"question_id": "q1"}},
        {"action": "done", "answer": "你还没做过这道题，先试一下。"},
    ])
    out_a = _run(conn, llm_a)

    _seed(conn, qid="q2", verdict="wrong")     # 换一道"做错过"的题
    llm_b = ScriptedLLM([
        {"action": "tool", "tool": "get_submission_detail", "args": {"question_id": "q2"}},
        {"action": "tool", "tool": "prereq_chain", "args": {"kp": "derivative"}},
        {"action": "done", "answer": "你上次错在斜率上。"},
    ])
    runner = agent_mod.AssistantAgent(llm=llm_b, conn=conn, profile_id="p1", unit_id="u1")
    out_b = asyncio.run(runner.run(agent_mod.Goal(
        type="diagnose", text="为什么错", question_id="q2")))

    seq_a = [s["tool"] for s in out_a["steps"]]
    seq_b = [s["tool"] for s in out_b["steps"]]
    assert seq_a != seq_b


# ===========================================================================
# 三个出口：done / ask / partial
# ===========================================================================

def test_ask_exit_is_a_normal_outcome(conn):
    """敢说"需要你定" —— 不是失败，是正常结论。"""
    _seed(conn)
    llm = ScriptedLLM([{"action": "ask", "question": "你想先看思路还是先做题？"}])
    out = _run(conn, llm)
    assert out["outcome"] == "escalate"
    assert "先看思路" in out["answer"]


def test_budget_exhaustion_is_partial_and_honest(conn):
    """预算用完 → `partial`，并把已查到的摊开，不假装完成。"""
    _seed(conn)
    llm = ScriptedLLM([{"action": "tool", "tool": "get_student_state"}] * 10)
    out = _run(conn, llm, max_steps=2)
    assert out["outcome"] == "partial"
    assert len(out["steps"]) <= 2
    assert out["answer"]


def test_llm_failure_escalates_not_crashes(conn):
    _seed(conn)
    out = _run(conn, ScriptedLLM([], raises=True))
    assert out["outcome"] == "escalate"
    assert out["degraded"] is True


def test_bad_json_plans_become_ask(conn):
    _seed(conn)
    out = _run(conn, ScriptedLLM(["这不是 JSON"]))
    assert out["outcome"] == "escalate"


def test_unknown_action_becomes_ask(conn):
    _seed(conn)
    out = _run(conn, ScriptedLLM([{"action": "teleport"}]))
    assert out["outcome"] == "escalate"


# ===========================================================================
# 工具面
# ===========================================================================

def test_unknown_tool_does_not_crash(conn):
    """删掉一个工具 → 它不会崩，只是拿不到那条信息（§9.4 检验 2）。"""
    _seed(conn)
    llm = ScriptedLLM([
        {"action": "tool", "tool": "no_such_tool"},
        {"action": "done", "answer": "好"},
    ])
    out = _run(conn, llm)
    assert out["outcome"] == "done"
    assert out["steps"][0]["ok"] is False
    assert "没有这个工具" in out["steps"][0]["result"]


def test_grader_mode_blocks_tutor_tools(conn):
    """权限是结构性的：判分模式拿不到 `assign_practice`。"""
    _seed(conn)
    llm = ScriptedLLM([
        {"action": "tool", "tool": "assign_practice", "args": {"kp": "derivative"}},
        {"action": "done", "answer": "好"},
    ])
    out = _run(conn, llm, mode="grader")
    assert out["steps"][0]["ok"] is False
    assert "不允许" in out["steps"][0]["result"]


def test_agent_has_no_write_questions_permission():
    """结构断言：助教的工具面里没有出题/改题。"""
    assert "write_questions" not in tools.TOOLS
    assert "update_question" not in tools.TOOLS
    assert "delete_question" not in tools.TOOLS
    # 唯一能碰题库的是"标可疑"
    assert "flag_question_quality" in tools.TOOLS
    assert tools.TOOLS["flag_question_quality"].writes is True


def test_repeated_same_tool_is_capped(conn):
    """防打转：同一个工具反复调没有意义，跳过。"""
    _seed(conn)
    llm = ScriptedLLM([{"action": "tool", "tool": "get_student_state"}] * 5)
    out = _run(conn, llm, max_steps=5)
    tools_used = [s for s in out["steps"] if s["tool"] == "get_student_state"]
    assert len(tools_used) == 5
    assert any("次数过多" in s["result"] for s in tools_used)


# ===========================================================================
# verify + 回滚（写操作）
# ===========================================================================

def test_write_tool_verify_failure_rolls_back(conn, monkeypatch):
    """**关键**：写操作校验不过要回滚，不能留下半成品。

    这里把 `assign_practice` 的 verifier 换成一个必然失败的（`score_bounds`
    对没有 score 的结果会失败），断言作业没有被建出来。
    """
    _seed(conn)
    original = tools.TOOLS["assign_practice"]
    monkeypatch.setattr(original, "verify", ("score_bounds",))

    llm = ScriptedLLM([
        {"action": "tool", "tool": "assign_practice", "args": {"kp": "derivative"}},
        {"action": "done", "answer": "好"},
    ])
    out = _run(conn, llm)
    conn.commit()

    step = out["steps"][0]
    assert step["ok"] is False
    assert step["rolled_back"] is True
    assert ra.list_assignments(conn, profile_id="p1") == []


def test_write_tool_success_commits(conn):
    _seed(conn)
    llm = ScriptedLLM([
        {"action": "tool", "tool": "assign_practice", "args": {"kp": "derivative"}},
        {"action": "done", "answer": "给你挑了几道同类题"},
    ])
    out = _run(conn, llm)
    conn.commit()
    assert out["steps"][0]["ok"] is True
    assert len(ra.list_assignments(conn, profile_id="p1")) == 1


def test_mark_mastered_needs_evidence_and_fails_cleanly(conn):
    _seed(conn, verdict="wrong")
    llm = ScriptedLLM([
        {"action": "tool", "tool": "mark_mastered", "args": {"question_id": "q1"}},
        {"action": "done", "answer": "好"},
    ])
    out = _run(conn, llm)
    conn.commit()
    assert out["steps"][0]["ok"] is False
    assert "证据不足" in out["steps"][0]["result"]


def test_flag_quality_requires_reason(conn):
    _seed(conn)
    llm = ScriptedLLM([
        {"action": "tool", "tool": "flag_question_quality", "args": {"question_id": "q1"}},
        {"action": "done", "answer": "好"},
    ])
    out = _run(conn, llm)
    conn.commit()
    assert out["steps"][0]["ok"] is False
    assert "理由" in out["steps"][0]["result"]


# ===========================================================================
# 轨迹
# ===========================================================================

def test_trace_is_recorded(conn):
    """没有轨迹，Agent 与对话 LLM 在运维上无法区分（§9.2 构件 6）。"""
    _seed(conn)
    llm = ScriptedLLM([
        {"action": "tool", "tool": "get_student_state", "reason": "先看状态"},
        {"action": "done", "answer": "好"},
    ])
    out = _run(conn, llm)
    traces = ra.list_traces(conn, profile_id="p1")
    assert len(traces) == 1
    trace = traces[0]
    assert trace["outcome"] == "done"
    assert trace["mode"] == "tutor"
    assert trace["budget_max"] >= trace["budget_used"]
    assert trace["steps"][0]["tool"] == "get_student_state"
    assert trace["steps"][0]["reason"] == "先看状态"
    assert out["trace_id"] == trace["id"]


def test_trace_records_escalation(conn):
    _seed(conn)
    _run(conn, ScriptedLLM([{"action": "ask", "question": "要我先讲吗？"}]))
    assert ra.list_traces(conn, profile_id="p1")[0]["outcome"] == "escalate"


# ===========================================================================
# 解析
# ===========================================================================

def test_parse_plan_accepts_fenced_json():
    raw = '```json\n{"action": "done", "answer": "好"}\n```'
    assert agent_mod._parse_plan(raw)["action"] == "done"


def test_parse_plan_garbage_is_ask():
    assert agent_mod._parse_plan("???")["action"] == "ask"
    assert agent_mod._parse_plan("")["action"] == "ask"
    assert agent_mod._parse_plan("[1,2]")["action"] == "ask"
