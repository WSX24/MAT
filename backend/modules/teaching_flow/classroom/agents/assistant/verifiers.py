"""校验器：外部可判定的纯函数表。

为什么必须有这一层
------------------
反思/自校验模式的产业级结论（见接口设计 §10.3）说得很难听：

    如果你指不出批评者参考的外部信号，就不要上反思环。
    自评在无法验证的任务上会把**对的答案改成错的**。

所以这里的每个 verifier 都必须是**纯函数或查库**，零 LLM、零网络。
它们回答的是「这个结果自相矛盾吗」，不是「这个结果好不好」。

调用约定
--------
    VERIFIERS[name](subject, state) -> {"ok": bool, "why": str, "payload": dict}

* `subject` 是被校验的对象（判分结果 / 题目 / 提交记录 …）
* `state` 是上下文（题、档案、连接信息 —— 由调用方装配）

失败**不抛异常**：校验器的职责是给出结论，不是中断流程。
"""

from __future__ import annotations

import sqlite3
from typing import Any, Callable

#: 每个 verifier 允许出现在哪些场景（用于挑默认集合）
SUBJECTS = ("submission", "question", "mistake", "assignment", "qa")

Verifier = Callable[[dict, dict], dict]


def _ok(payload: dict | None = None) -> dict:
    return {"ok": True, "why": "", "payload": payload or {}}


def _fail(why: str, payload: dict | None = None) -> dict:
    return {"ok": False, "why": why, "payload": payload or {}}


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


# ===========================================================================
# 判分结果（submission）
# ===========================================================================

def score_bounds(subject: dict, state: dict) -> dict:
    """分数必须在 [0, max_score]，且不能是 NaN / None（除非 verdict=suspect）。

    这是最便宜也最有效的一道闸：判分链上任何一处算错，这里都会拦住。
    """
    verdict = str(subject.get("verdict") or "")
    score = subject.get("score")
    max_score = _num(subject.get("max_score"), 0.0)

    if verdict == "suspect":
        if score not in (None, ""):
            return _fail(f"suspect 的题不该有分数，实际 {score}")
        return _ok({"score": None, "max_score": max_score})

    if score is None:
        return _fail("有结论却没有分数")
    value = _num(score, float("nan"))
    if value != value:                      # NaN
        return _fail("分数是 NaN")
    if max_score <= 0:
        return _fail(f"满分不合法：{max_score}")
    if value < -1e-6 or value > max_score + 1e-6:
        return _fail(f"分数越界：{value} 不在 [0, {max_score}]")
    return _ok({"score": value, "max_score": max_score})


def points_coverage(subject: dict, state: dict) -> dict:
    """每个 rubric 要点都必须有判定，不能漏。

    漏一个要点 = 学生可能白丢那一部分分，而且没人发现。
    """
    rubric = _as_list((state.get("question") or {}).get("rubric"))
    if not rubric:
        return _ok({"skipped": "no rubric"})
    hits = {str(h.get("point_id")) for h in _as_list((subject.get("detail") or {}).get("points"))}
    if not hits:
        hits = {str(h.get("point_id")) for h in _as_list(state.get("point_hits"))}
    missing = [str(p.get("id")) for p in rubric if str(p.get("id")) not in hits]
    if missing:
        return _fail(f"这些要点没有判定：{', '.join(missing)}", {"missing": missing})
    return _ok({"points": len(rubric)})


def step_monotonic(subject: dict, state: dict) -> dict:
    """步骤分不能超过满分，且 ok 步骤的分数之和 <= 总分。"""
    detail = subject.get("detail") or {}
    steps = _as_list(detail.get("steps"))
    if not steps:
        return _ok({"skipped": "no steps"})
    max_score = _num(subject.get("max_score"), 0.0)
    got = sum(_num(s.get("score")) for s in steps if s.get("status") == "ok")
    if max_score and got > max_score + 1e-6:
        return _fail(f"步骤分之和 {got} 超过满分 {max_score}")
    return _ok({"got": round(got, 2), "max_score": max_score})


def unit_consistency(subject: dict, state: dict) -> dict:
    """参考答案不能和课件/plan.json 矛盾。

    数据来源是 `state['plan_units']`（该单元讲解单元的 `summary` 列表）。
    做法很粗但有效：答案里出现的关键实体，如果在 plan 里被明确否定，就报存疑。
    真正的语义一致性由教师侧的自检负责；这里只挡"明显打架"。
    """
    answer = str((state.get("question") or {}).get("answer") or "").strip()
    plan_text = " ".join(str(s) for s in (state.get("plan_units") or []))
    if not answer or not plan_text:
        return _ok({"skipped": "no plan"})
    # 只做一个极保守的检查：答案里的"不是 X" 与 plan 里的 "是 X" 同时出现
    negs = _negations(answer)
    hits = [n for n in negs if n and n in plan_text]
    if hits:
        return _fail(f"参考答案与课件可能矛盾：{', '.join(hits[:3])}", {"conflicts": hits[:3]})
    return _ok()


def _negations(text: str) -> list[str]:
    """粗提「不是X / 不包含X」里的 X（长度 >= 2，避免噪声）。"""
    import re

    out = []
    for m in re.finditer(r"(?:不是|不属于|不包含|不能|不会)([\u4e00-\u9fffA-Za-z0-9]{2,8})", text):
        out.append(m.group(1))
    return out


# ===========================================================================
# 题目（question）
# ===========================================================================

def kp_exists(subject: dict, state: dict) -> dict:
    """题目的 kp 必须能在概念图里找到。

    挂不上的 kp → 判分后归不了错题本、算不了薄弱点 → 这道题对分析是废的。
    """
    kps = _str_list(state.get("kp") or subject.get("kp"))
    if not kps:
        return _fail("题目没有 kp")
    conn: sqlite3.Connection | None = state.get("conn")
    if conn is None:
        return _ok({"skipped": "no conn", "kp": kps})
    missing = []
    for kp in kps:
        row = conn.execute("SELECT 1 FROM kp_nodes WHERE id=?", (kp,)).fetchone()
        if row is None:
            missing.append(kp)
    if missing:
        return _fail(f"这些 kp 不在概念图里：{', '.join(missing)}", {"missing": missing})
    return _ok({"kp": kps})


def questions_available(subject: dict, state: dict) -> dict:
    """组卷结果不能是空的，也不能混进存疑题。"""
    ids = _str_list(state.get("question_ids") or subject.get("question_ids"))
    if not ids:
        return _fail("这个单元没有可用的题")
    conn: sqlite3.Connection | None = state.get("conn")
    if conn is None:
        return _ok({"count": len(ids)})
    marks = ",".join("?" * len(ids))
    rows = conn.execute(
        f"SELECT id, status, quality_flag FROM questions WHERE id IN ({marks})", ids
    ).fetchall()
    bad = [r["id"] for r in rows
           if (r["status"] or "available") != "available" or r["quality_flag"] == "suspect"]
    if bad:
        return _fail(f"这些题不可用：{', '.join(bad[:5])}", {"bad": bad})
    return _ok({"count": len(ids)})


# ===========================================================================
# 错题 / 掌握
# ===========================================================================

def verdict_not_correct(subject: dict, state: dict) -> dict:
    """只有 partial / wrong 才记错题。做对了还进错题本，错题本就没意义了。"""
    verdict = str(subject.get("verdict") or "")
    if verdict not in ("partial", "wrong"):
        return _fail(f"verdict={verdict or '空'} 不该记错题")
    return _ok({"verdict": verdict})


def evidence_sufficient(subject: dict, state: dict) -> dict:
    """把错题标成「已掌握」需要证据：至少 N 道同 kp 题连续做对。

    N 默认 2（单人自学，门槛太高会永远标不上）。
    """
    need = int(state.get("need") or 2)
    got = int(state.get("evidence_count") or subject.get("evidence_count") or 0)
    if got < need:
        return _fail(f"证据不足：{got}/{need} 道同知识点题做对")
    return _ok({"evidence": got, "need": need})


# ===========================================================================
# 答疑（qa）
# ===========================================================================

def no_answer_leak(subject: dict, state: dict) -> dict:
    """策略不是 give_answer 时，回复里不能出现最终答案。

    这是硬规则，不是提示词（接口设计 §3.5）：
    学生会对抗性地套答案（arXiv 2604.18660），所以输出前必须过一道确定性检查。
    """
    strategy = str(subject.get("strategy") or state.get("strategy") or "")
    text = str(subject.get("text") or subject.get("answer") or "")
    if strategy == "give_answer":
        return _ok({"skipped": "strategy=give_answer"})

    answer = str((state.get("question") or {}).get("answer_key")
                 or (state.get("question") or {}).get("answer") or "").strip()
    if not answer:
        return _ok({"skipped": "no answer to leak"})

    from .grading import normalize

    needle = normalize(answer)
    if len(needle) < 2:
        return _ok({"skipped": "answer too short"})
    if needle in normalize(text):
        return _fail("回复里出现了最终答案", {"strategy": strategy, "answer": answer})
    return _ok({"strategy": strategy})


def on_topic(subject: dict, state: dict) -> dict:
    """回复要和当前单元/问题沾边。

    判据很宽：命中任一 kp 名、或命中当前页摘要里的一个 4 字以上片段，就算相关。
    宁可放过，也不要把一条正常回复判成跑题。
    """
    text = str(subject.get("text") or subject.get("answer") or "")
    if not text.strip():
        return _fail("回复是空的")
    anchors = _str_list(state.get("anchors"))
    if not anchors:
        return _ok({"skipped": "no anchors"})
    for a in anchors:
        if a and a in text:
            return _ok({"hit": a[:20]})
    return _fail("回复与当前单元无关", {"anchors": [a[:20] for a in anchors[:3]]})


# ===========================================================================
# 注册表与执行
# ===========================================================================

VERIFIERS: dict[str, Verifier] = {
    "score_bounds": score_bounds,
    "points_coverage": points_coverage,
    "step_monotonic": step_monotonic,
    "unit_consistency": unit_consistency,
    "kp_exists": kp_exists,
    "questions_available": questions_available,
    "verdict_not_correct": verdict_not_correct,
    "evidence_sufficient": evidence_sufficient,
    "no_answer_leak": no_answer_leak,
    "on_topic": on_topic,
}

#: 各场景默认跑哪些（顺序即执行顺序：便宜的在前）
DEFAULT_SETS: dict[str, tuple[str, ...]] = {
    "submission": ("score_bounds", "points_coverage", "step_monotonic"),
    "question": ("kp_exists",),
    "mistake": ("verdict_not_correct",),
    "assignment": ("questions_available",),
    "qa": ("no_answer_leak",),
}


def run_verifiers(names: list[str] | tuple[str, ...], subject: dict,
                  state: dict | None = None) -> dict:
    """跑一组校验。

    返回 `{"ok": bool, "results": [{name, ok, why, payload}], "failed": [name…]}`。
    任何一个失败，`ok=False` —— 但**不短路**：把所有失败一次报全，
    否则修一个跑一次，来回猜。
    """
    state = state or {}
    results: list[dict] = []
    failed: list[str] = []
    for name in names:
        fn = VERIFIERS.get(name)
        if fn is None:
            results.append({"name": name, "ok": False, "why": f"未注册的校验器：{name}",
                            "payload": {}})
            failed.append(name)
            continue
        try:
            one = fn(subject, state) or {}
        except Exception as exc:            # 校验器自己崩了，也要给结论而不是 500
            one = {"ok": False, "why": f"{type(exc).__name__}: {exc}", "payload": {}}
        results.append({"name": name, "ok": bool(one.get("ok")),
                        "why": one.get("why", ""), "payload": one.get("payload", {})})
        if not one.get("ok"):
            failed.append(name)
    return {"ok": not failed, "results": results, "failed": failed}


def run_default(kind: str, subject: dict, state: dict | None = None) -> dict:
    """跑某场景的默认集合。"""
    return run_verifiers(DEFAULT_SETS.get(kind, ()), subject, state)


def _str_list(raw: Any) -> list[str]:
    """字符串列表（kp / question_ids / anchors）。

    不能复用 `_as_list`：那个只留 dict（rubric / points 用），
    字符串数组进去会被全部过滤掉 —— 这个 bug 曾让 kp_exists 永远返回"题目没有 kp"。
    """
    if isinstance(raw, list):
        return [str(x) for x in raw if str(x).strip()]
    if isinstance(raw, str) and raw.strip():
        import json
        try:
            val = json.loads(raw)
        except (TypeError, ValueError):
            return [raw] if raw.strip() else []
        return [str(x) for x in val if str(x).strip()] if isinstance(val, list) else []
    return []


def _as_list(raw: Any) -> list[dict]:
    if isinstance(raw, list):
        return [x for x in raw if isinstance(x, dict)]
    if isinstance(raw, str) and raw.strip():
        import json
        try:
            val = json.loads(raw)
            return [x for x in val if isinstance(x, dict)] if isinstance(val, list) else []
        except (TypeError, ValueError):
            return []
    return []
