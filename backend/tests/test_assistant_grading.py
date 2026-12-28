"""判分纯函数（A-01 / A-02 / A-03）。

这一组用例的立场：**判分链上凡是能用纯函数断言的地方，一律不碰 LLM。**
所以本文件不 import `llm.py`，也不需要 key。

覆盖口径对应接口设计 §12.7：

* `grade_objective`：正确/错误/空答/全角半角/同义别名/多答案
* `compose_score`：全命中=满分 / 全不中=0 / 权重和≠1 / 缺要点
* `align_steps`：全对/缺步/错步/多写/顺序乱/等价写法
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.modules.teaching_flow.classroom.agents.assistant import grading as G  # noqa: E402


# ===========================================================================
# A-01 客观题
# ===========================================================================

def test_choice_accepts_various_forms():
    q = {"type": "choice", "answer_key": "B", "score": 2}
    for answer in ("B", "b", "选B", "答案是B", "B."):
        r = G.grade_objective(q, answer)
        assert r["verdict"] == "correct", answer
        assert r["score"] == 2.0


def test_choice_wrong_and_empty():
    q = {"type": "choice", "answer_key": "B", "score": 2}
    assert G.grade_objective(q, "C")["verdict"] == "wrong"
    assert G.grade_objective(q, "")["verdict"] == "wrong"
    assert G.grade_objective(q, "   ")["verdict"] == "wrong"


def test_judge_accepts_symbols():
    q = {"type": "judge", "answer_key": "对", "score": 1}
    for answer in ("对", "√", "正确", "是"):
        assert G.grade_objective(q, answer)["verdict"] == "correct", answer
    for answer in ("错", "×", "错误", "否"):
        assert G.grade_objective(q, answer)["verdict"] == "wrong", answer


def test_fill_fullwidth_and_aliases():
    q = {"type": "fill", "answer_key": "叶绿体", "score": 2,
         "rubric": [{"id": "p1", "text": "叶绿体", "aliases": ["chloroplast"]}]}
    assert G.grade_objective(q, "叶绿体")["verdict"] == "correct"
    assert G.grade_objective(q, "叶绿体（chloroplast）")["verdict"] == "correct"
    assert G.grade_objective(q, "chloroplast")["verdict"] == "correct"
    assert G.grade_objective(q, "线粒体")["verdict"] == "wrong"


def test_fill_multiple_accepted_answers():
    q = {"type": "fill", "answer_key": "斜率|切线斜率", "score": 2}
    assert G.grade_objective(q, "切线斜率")["verdict"] == "correct"
    assert G.grade_objective(q, "斜率")["verdict"] == "correct"


def test_unknown_type_is_suspect_not_wrong():
    """不认识的题型不猜 —— 判 wrong 会污染错题本。"""
    r = G.grade_objective({"type": "weird", "score": 2}, "x")
    assert r["verdict"] == "suspect"
    assert r["score"] is None


# ===========================================================================
# A-02 要点合成
# ===========================================================================

RUBRIC = [{"id": "p1", "text": "光合作用发生在叶绿体", "weight": 0.4},
          {"id": "p2", "text": "分为光反应与暗反应", "weight": 0.6}]


def test_compose_all_hit_is_full_score():
    hits = [{"point_id": "p1", "hit": True}, {"point_id": "p2", "hit": True}]
    r = G.compose_score(hits, RUBRIC, max_score=10)
    assert r["score"] == 10.0
    assert r["verdict"] == "correct"


def test_compose_none_hit_is_zero():
    r = G.compose_score([], RUBRIC, max_score=10)
    assert r["score"] == 0.0
    assert r["verdict"] == "wrong"


def test_compose_weighted_partial():
    hits = [{"point_id": "p1", "hit": True}, {"point_id": "p2", "hit": False}]
    r = G.compose_score(hits, RUBRIC, max_score=10)
    assert r["score"] == 4.0
    assert r["verdict"] == "partial"
    assert r["detail"]["ratio"] == 0.4


def test_compose_normalizes_bad_weights():
    """权重和不是 1 时归一化 —— 否则学生全答对也拿不到满分。"""
    rubric = [{"id": "a", "weight": 0.2}, {"id": "b", "weight": 0.5}]
    hits = [{"point_id": "a", "hit": True}, {"point_id": "b", "hit": True}]
    r = G.compose_score(hits, rubric, max_score=10)
    assert r["score"] == 10.0
    assert r["detail"]["weights_normalized"] is True


def test_compose_zero_weights_splits_evenly():
    rubric = [{"id": "a", "weight": 0}, {"id": "b", "weight": 0}]
    r = G.compose_score([{"point_id": "a", "hit": True}], rubric, max_score=10)
    assert r["score"] == 5.0


def test_compose_without_rubric_is_suspect():
    r = G.compose_score([], [], max_score=10)
    assert r["verdict"] == "suspect"
    assert r["score"] is None


def test_compose_missing_point_hit_counts_as_miss():
    """只给一个要点的判定，另一个按"没命中"算 —— 不能默认给分。"""
    r = G.compose_score([{"point_id": "p1", "hit": True}], RUBRIC, max_score=10)
    assert r["score"] == 4.0


# ===========================================================================
# A-03 步骤分
# ===========================================================================

STEP_MODEL = {
    "score": 10,
    "steps": [
        {"id": "s1", "expect": "f'(x)=2x-2", "score": 2},
        {"id": "s2", "expect": "f'(1)=0", "score": 2},
        {"id": "s3", "expect": "f(1)=-1", "score": 2},
        {"id": "s4", "expect": "y=-1", "score": 4},
    ],
}


def _statuses(align):
    return [a["status"] for a in align]


def test_steps_all_correct():
    ans = "f'(x)=2x-2\nf'(1)=0\nf(1)=-1\ny=-1"
    r = G.grade_question({"type": "calc", "score": 10, "step_model": STEP_MODEL}, ans)
    assert r["score"] == 10.0
    assert r["verdict"] == "correct"
    assert _statuses(r["detail"]["steps"]) == ["ok"] * 4


def test_steps_missing_last_two():
    ans = "f'(x)=2x-2\nf'(1)=0"
    r = G.grade_question({"type": "calc", "score": 10, "step_model": STEP_MODEL}, ans)
    assert r["score"] == 4.0
    assert _statuses(r["detail"]["steps"]) == ["ok", "ok", "missing", "missing"]


def test_steps_only_answer_is_partial_not_full():
    """只写 `y=-1` 不能把 `f(1)=-1` 也算对 —— 右值相同会误配（三趟匹配修的就是这个）。"""
    r = G.grade_question({"type": "calc", "score": 10, "step_model": STEP_MODEL}, "y=-1")
    assert r["score"] == 4.0
    assert _statuses(r["detail"]["steps"]) == ["missing", "missing", "missing", "ok"]


def test_steps_out_of_order_still_matches():
    ans = "y=-1\nf(1)=-1\nf'(1)=0\nf'(x)=2x-2"
    r = G.grade_question({"type": "calc", "score": 10, "step_model": STEP_MODEL}, ans)
    assert r["score"] == 10.0


def test_steps_equivalent_wording():
    """`所以 y=-1` 这种带前缀的写法要能配上。"""
    ans = "f'(x)=2x-2；f'(1)=0；f(1)=-1；所以 y=-1"
    r = G.grade_question({"type": "calc", "score": 10, "step_model": STEP_MODEL}, ans)
    assert r["score"] == 10.0


def test_steps_fullwidth_and_spaces():
    ans = "f'(x) = 2x－2\nf'(1) = 0\nf(1) = －1\ny = －1"
    r = G.grade_question({"type": "calc", "score": 10, "step_model": STEP_MODEL}, ans)
    assert r["score"] == 10.0


def test_steps_empty_answer_is_wrong():
    r = G.grade_question({"type": "calc", "score": 10, "step_model": STEP_MODEL}, "")
    assert r["score"] == 0.0
    assert r["verdict"] == "wrong"


def test_steps_wrong_lines_marked_wrong():
    ans = "f'(x)=x\nf'(1)=1\nf(1)=1"
    r = G.grade_question({"type": "calc", "score": 10, "step_model": STEP_MODEL}, ans)
    assert r["verdict"] == "wrong"
    statuses = _statuses(r["detail"]["steps"])
    assert statuses[:3] == ["wrong", "wrong", "wrong"]


def test_steps_score_never_exceeds_max():
    """步骤分之和超过满分时按比例压回 —— 数据问题不该让学生拿超分。"""
    sm = {"score": 10, "steps": [{"id": "a", "expect": "1", "score": 6},
                                 {"id": "b", "expect": "2", "score": 6}]}
    r = G.score_steps([{"step_id": "a", "status": "ok", "score": 6},
                       {"step_id": "b", "status": "ok", "score": 6}], sm)
    assert r["score"] == 10.0


def test_steps_without_model_is_suspect():
    r = G.grade_question({"type": "calc", "score": 10}, "x")
    assert r["verdict"] == "suspect"


def test_steps_extra_lines_do_not_reduce_score():
    """多写的行不扣分（鼓励写过程）。"""
    ans = "f'(x)=2x-2\nf'(1)=0\nf(1)=-1\ny=-1\n（检查一遍）"
    r = G.grade_question({"type": "calc", "score": 10, "step_model": STEP_MODEL}, ans)
    assert r["score"] == 10.0


# ===========================================================================
# 归一化
# ===========================================================================

def test_normalize_strips_punctuation_and_case():
    assert G.normalize("  Chloroplast 。") == "chloroplast"
    assert G.normalize("ＡＢＣ") == "abc"


def test_normalize_expr_unifies_symbols():
    assert G.normalize_expr("２×３") == "2*3"
    assert G.normalize_expr("x = 1") == "x=1"


# ===========================================================================
# 降级
# ===========================================================================

def test_short_grade_without_llm_degrades_not_crashes():
    """无 key 时 A-02 走规则兜底：判得粗，但**不能 500**。"""
    q = {"type": "short", "score": 8, "rubric": [
        {"id": "p1", "text": "切线斜率", "weight": 1.0, "aliases": ["切线的斜率"]}]}
    r = G.grade_short(q, "导数的几何意义就是切线的斜率")
    assert r["verdict"] == "correct"
    assert r["degraded"] is True


def test_short_grade_uses_supplied_extraction():
    q = {"type": "short", "score": 8, "rubric": [
        {"id": "p1", "text": "切线斜率", "weight": 1.0, "aliases": []}]}
    r = G.grade_short(q, "任意", extracted=["切线斜率"])
    assert r["degraded"] is False


# ===========================================================================
# A-02 的 LLM 路径（judge_points_llm / grade_short_async）
# ===========================================================================

import asyncio  # noqa: E402
import json  # noqa: E402


class ScriptedLLM:
    """按脚本返回文本的假模型（与 test_assistant_qa 里那个同形）。"""

    def __init__(self, replies=None, *, raises=False):
        self.replies = list(replies or [])
        self.raises = raises
        self.calls = []

    async def chat(self, messages, **kwargs):
        self.calls.append(messages)
        if self.raises:
            raise RuntimeError("服务不可用")
        return self.replies.pop(0) if self.replies else ""


SHORT_Q = {
    "type": "short", "score": 10,
    "rubric": [
        {"id": "p1", "text": "光合作用发生在叶绿体", "weight": 0.5,
         "aliases": ["叶绿体中进行"]},
        {"id": "p2", "text": "分为光反应与暗反应", "weight": 0.5,
         "aliases": ["光反应、暗反应"]},
    ],
}


def test_judge_points_llm_one_call_for_all_points():
    """2 个要点只调 1 次模型 —— 不是每点一次。"""
    llm = ScriptedLLM([json.dumps({"hits": [
        {"point_id": "p1", "hit": True, "evidence": "叶绿体里进行"},
        {"point_id": "p2", "hit": False, "evidence": ""},
    ]}, ensure_ascii=False)])
    hits = asyncio.run(G.judge_points_llm(SHORT_Q["rubric"], "叶绿体里进行", llm=llm))
    assert len(llm.calls) == 1
    assert [h["hit"] for h in hits] == [True, False]
    assert hits[0]["judged_by"] == G.JUDGED_BY_LLM
    assert hits[0]["evidence"] == "叶绿体里进行"


def test_judge_points_llm_fills_missing_with_rule():
    """模型漏判某个要点 → 该点用规则兜底，并标出来。"""
    llm = ScriptedLLM([json.dumps({"hits": [
        {"point_id": "p1", "hit": True, "evidence": "叶绿体里进行"},
    ]}, ensure_ascii=False)])
    hits = asyncio.run(G.judge_points_llm(
        SHORT_Q["rubric"], "叶绿体里进行，光反应、暗反应", llm=llm))
    assert hits[1]["judged_by"] == G.JUDGED_BY_FALLBACK
    assert hits[1]["hit"] is True          # 规则能匹配到别名


def test_judge_points_llm_bad_json_falls_back_to_rule():
    """模型吐垃圾 → 每个要点都用规则兜底（不是返回空，也不是全部判错）。"""
    llm = ScriptedLLM(["这不是 JSON"])
    hits = asyncio.run(G.judge_points_llm(
        SHORT_Q["rubric"], "叶绿体中进行，光反应、暗反应", llm=llm))
    assert len(hits) == 2
    assert all(h["judged_by"] == G.JUDGED_BY_FALLBACK for h in hits)
    assert all(h["hit"] is True for h in hits)   # 规则能匹配到别名


def test_judge_points_llm_accepts_fenced_json():
    payload = '```json\n{"hits":[{"point_id":"p1","hit":true,"evidence":"e"}]}\n```'
    llm = ScriptedLLM([payload])
    hits = asyncio.run(G.judge_points_llm(SHORT_Q["rubric"], "x", llm=llm))
    assert hits[0]["hit"] is True


def test_grade_short_async_uses_llm_judgement():
    """同义改写：规则判 0，模型判满分。"""
    answer = "叶绿体里进行的，先光反应后暗反应"
    llm = ScriptedLLM([json.dumps({"hits": [
        {"point_id": "p1", "hit": True, "evidence": "叶绿体里进行的"},
        {"point_id": "p2", "hit": True, "evidence": "先光反应后暗反应"},
    ]}, ensure_ascii=False)])

    rule = G.grade_short(SHORT_Q, answer)
    llm_result = asyncio.run(G.grade_short_async(SHORT_Q, answer, llm=llm))

    assert rule["score"] == 0.0            # 规则兜底判不出来
    assert llm_result["score"] == 10.0     # 模型能判出来
    assert llm_result["degraded"] is False


def test_grade_short_async_partial_credit():
    llm = ScriptedLLM([json.dumps({"hits": [
        {"point_id": "p1", "hit": True, "evidence": "e"},
        {"point_id": "p2", "hit": False, "evidence": ""},
    ]}, ensure_ascii=False)])
    r = asyncio.run(G.grade_short_async(SHORT_Q, "x", llm=llm))
    assert r["score"] == 5.0
    assert r["verdict"] == "partial"


def test_grade_short_async_without_llm_degrades():
    r = asyncio.run(G.grade_short_async(SHORT_Q, "叶绿体中进行", llm=None))
    assert r["degraded"] is True
    assert r["score"] == 5.0               # 规则只认出一个要点


def test_grade_short_async_llm_failure_degrades():
    r = asyncio.run(G.grade_short_async(SHORT_Q, "叶绿体中进行",
                                        llm=ScriptedLLM(raises=True)))
    assert r["degraded"] is True
    assert r["score"] is not None


def test_grade_short_async_marks_degraded_when_rule_fallback_used():
    """模型漏判一个要点 → 整体标 degraded（质量不同，要能看见）。"""
    llm = ScriptedLLM([json.dumps({"hits": [
        {"point_id": "p1", "hit": True, "evidence": "e"},
    ]}, ensure_ascii=False)])
    r = asyncio.run(G.grade_short_async(SHORT_Q, "叶绿体中进行", llm=llm))
    assert r["degraded"] is True


def test_grade_question_async_objective_never_calls_llm():
    llm = ScriptedLLM([json.dumps({"hits": []})])
    r = asyncio.run(G.grade_question_async(
        {"type": "choice", "answer_key": "A", "score": 2}, "A", llm=llm))
    assert r["verdict"] == "correct"
    assert llm.calls == []                 # 客观题不该调模型


def test_grade_question_async_calc_never_calls_llm():
    """步骤题走结构化对齐，也不调模型（TutorGym：LLM 判步骤不如随机）。"""
    llm = ScriptedLLM([json.dumps({"hits": []})])
    sm = {"score": 4, "steps": [{"id": "s1", "expect": "x=1", "score": 4}]}
    r = asyncio.run(G.grade_question_async(
        {"type": "calc", "score": 4, "step_model": sm}, "x=1", llm=llm))
    assert r["score"] == 4.0
    assert llm.calls == []


def test_grade_question_async_calc_without_step_model_uses_short():
    """没有步骤模型的计算题退回要点匹配（有 rubric 的话）。"""
    llm = ScriptedLLM([json.dumps({"hits": [
        {"point_id": "p1", "hit": True, "evidence": "e"},
        {"point_id": "p2", "hit": True, "evidence": "e"},
    ]}, ensure_ascii=False)])
    r = asyncio.run(G.grade_question_async(
        {"type": "calc", "score": 10, "rubric": SHORT_Q["rubric"]}, "x", llm=llm))
    assert r["score"] == 10.0
