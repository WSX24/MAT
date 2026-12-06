"""教学经验蒸馏与检索（第四层记忆）。

前三层记忆是「这次对话 / 这个学生 / 这门课的知识」，第四层是**「这类困境该怎么教」**。
它不属于任何单次对话，也不完全属于某个学生 —— 是这个助教在长期使用里攒下的判断。

来源：REAT（arXiv 2609.29804）的 Observer-Critic-Mentor 蒸馏，这里简化成两步：

    Observer：这段对话里，学生卡在什么困境上
    Critic  ：哪个策略起了作用（用**后续得分变化**当信号，不用模型自评）

⚠️ 关键设计：**效果信号来自 `submissions`，不是模型自己说"我觉得有用"**。
§10.3 的教训：没有外部信号的自我评价会退化成剧场。

冷启动为空。检索时按 `kp` 精确 + `outcome_delta` 排序，最多注入 3 条 ——
多了会把 prompt 塞满，反而干扰判断。
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from datetime import datetime, timedelta
from typing import Any

from backend.modules.teaching_flow.classroom.store import repo_assistant as ra

from . import strategies

log = logging.getLogger("classroom.agents.experiences")

#: 一段对话至少要几轮才值得蒸馏
MIN_TURNS = 4

#: 效果信号的回看窗口（答疑之后多久内的作答算"效果"）
EFFECT_WINDOW_HOURS = 24

#: 注入 prompt 的经验条数上限
MAX_INJECT = 3


# ===========================================================================
# Observer：从对话里认困境
# ===========================================================================

#: 困境的类型（`situation` 归类）。这些是**反复出现**的教学困境，
#: 不是随便一句学生原话 —— 只有可复用的归类才值得存进经验库。
SITUATIONS = {
    "can_recite_not_apply": "能背定义但不会代入具体数值",
    "confuses_similar": "把两个相近的概念搞混",
    "skips_steps": "跳步，中间过程不写",
    "misreads_question": "审题错，答的不是问的",
    "no_starting_point": "连第一步都不知道怎么下笔",
    "lost_prerequisite": "前置知识缺口，当前内容听不懂",
    "emotional_block": "情绪上先垮了，不是能力问题",
}


def observe(turns: list[dict], *, kp: str = "") -> dict | None:
    """从一段答疑对话里认出困境。返回 `{situation, evidence}` 或 None。

    纯规则：靠学生话语里的线索归类。宁可认不出（返回 None），
    也不要硬归到一个错的类别 —— 错的经验比没有经验更糟。
    """
    student_text = " ".join(str(t.get("text") or "") for t in turns
                            if t.get("role") == "student")
    if not student_text.strip():
        return None

    rules = [
        ("emotional_block", ("烦", "崩溃", "放弃", "学不会", "我不行", "太难了")),
        ("no_starting_point", ("从哪开始", "怎么下笔", "第一步", "不知道怎么写", "没思路")),
        ("skips_steps", ("跳步", "过程不用写", "直接出结果", "中间不用")),
        ("misreads_question", ("我答的不是", "看错题", "理解错题意", "原来问的是")),
        ("confuses_similar", ("搞混", "分不清", "弄混", "这两个一样吗", "区别是啥")),
        ("can_recite_not_apply", ("背了", "记住了但", "会背", "一算就", "套不进去")),
        ("lost_prerequisite", ("前面没学", "基础差", "前置", "听不懂上一节")),
    ]
    for situation, cues in rules:
        if any(cue in student_text for cue in cues):
            return {"situation": situation,
                    "evidence": _clip(student_text, 80)}
    return None


# ===========================================================================
# Critic：用后续得分变化判断策略是否有效
# ===========================================================================

def effect_of(conn: sqlite3.Connection, *, profile_id: str, kp: str,
              since: str, strategy: str) -> dict:
    """答疑之后 24 小时内，同一 kp 上的作答表现。

    返回 `{delta, before, after, samples}`。**没有样本时 delta=0、samples=0** ——
    不把"没数据"当成"有效"或"无效"。
    """
    if not kp:
        return {"delta": 0.0, "before": 0.0, "after": 0.0, "samples": 0}

    try:
        start = datetime.fromisoformat(str(since))
    except ValueError:
        return {"delta": 0.0, "before": 0.0, "after": 0.0, "samples": 0}
    end = start + timedelta(hours=EFFECT_WINDOW_HOURS)

    rows = conn.execute(
        "SELECT s.score, s.max_score, s.graded_at, q.kp AS q_kp"
        " FROM submissions s JOIN questions q ON q.id=s.question_id"
        " WHERE s.profile_id=? AND s.verdict != 'suspect'"
        " AND s.graded_at BETWEEN ? AND ?",
        (profile_id, since, end.isoformat(timespec="seconds")),
    ).fetchall()

    hits = [r for r in rows if kp in _str_list(r["q_kp"])]
    if not hits:
        return {"delta": 0.0, "before": 0.0, "after": 0.0, "samples": 0}

    after = _rate(hits)
    before = _rate_before(conn, profile_id=profile_id, kp=kp, before=since)
    return {"delta": round(after - before, 4), "before": round(before, 4),
            "after": round(after, 4), "samples": len(hits)}


def _rate(rows) -> float:
    got = sum(float(r["score"] or 0) for r in rows)
    total = sum(float(r["max_score"] or 0) for r in rows)
    return got / total if total else 0.0


def _rate_before(conn: sqlite3.Connection, *, profile_id: str, kp: str,
                 before: str) -> float:
    rows = conn.execute(
        "SELECT s.score, s.max_score, q.kp AS q_kp"
        " FROM submissions s JOIN questions q ON q.id=s.question_id"
        " WHERE s.profile_id=? AND s.verdict != 'suspect' AND s.graded_at < ?",
        (profile_id, before),
    ).fetchall()
    hits = [r for r in rows if kp in _str_list(r["q_kp"])]
    return _rate(hits) if hits else 0.0


# ===========================================================================
# 蒸馏
# ===========================================================================

def distill(conn: sqlite3.Connection, qa_id: str, *, llm: Any = None,
            min_turns: int = MIN_TURNS) -> dict | None:
    """把一段答疑对话蒸馏成一条经验。返回写入的行，或 None（不值得存）。

    三种情况不蒸馏（都会让经验库变成噪声）：

    * 对话太短（< `min_turns`）
    * 认不出困境（`observe` 返回 None）
    * 没有任何效果样本（`samples == 0`）—— 不知道有没有用，就不记
    """
    session = ra.get_qa_session(conn, qa_id)
    if session is None:
        return None
    turns = ra.list_turns(conn, qa_id, limit=200)
    if len(turns) < min_turns:
        return None

    assistant_turns = [t for t in turns if t.get("role") == "assistant"]
    if not assistant_turns:
        return None
    # 用最后一条助手回复的策略当"这段对话用的策略"
    strategy = str(assistant_turns[-1].get("strategy") or "")
    if strategy not in strategies.STRATEGIES:
        return None

    profile_id = session["profile_id"]
    unit_id = session.get("unit_id") or ""
    kp = _kp_of_unit(conn, unit_id)

    found = observe(turns, kp=kp)
    if found is None:
        return None

    since = str(assistant_turns[-1].get("ts") or "")
    effect = effect_of(conn, profile_id=profile_id, kp=kp,
                       since=since, strategy=strategy)
    if effect["samples"] == 0:
        return None

    situation = found["situation"]
    summary = _situation_text(situation, llm=llm)
    return ra.upsert_experience(
        conn,
        scope="kp" if kp else "global",
        course_id=_course_of_unit(conn, unit_id),
        kp=kp,
        situation=summary,
        strategy=strategy,
        outcome_delta=effect["delta"],
        evidence_count=1,
        source_qa_id=qa_id,
    )


def distill_pending(conn: sqlite3.Connection, *, limit: int = 20,
                    llm: Any = None) -> dict:
    """批量蒸馏"还没蒸馏过"的答疑会话。

    判据：`qa_turns` 里有 ≥ `MIN_TURNS` 轮，且 `pedagogy_experiences.source_qa_id`
    里还没有它。幂等：重复调用不会重复入库。
    """
    done = {r["source_qa_id"] for r in
            conn.execute("SELECT DISTINCT source_qa_id FROM pedagogy_experiences"
                         " WHERE source_qa_id IS NOT NULL")}
    rows = conn.execute(
        "SELECT qa_id, COUNT(*) AS n FROM qa_turns GROUP BY qa_id"
        " HAVING n >= ? ORDER BY MAX(id) DESC LIMIT ?",
        (MIN_TURNS, max(1, int(limit))),
    ).fetchall()

    made, skipped = [], 0
    for row in rows:
        qa_id = row["qa_id"]
        if qa_id in done:
            skipped += 1
            continue
        exp = distill(conn, qa_id, llm=llm)
        if exp is not None:
            made.append(exp)
    return {"distilled": len(made), "skipped": skipped, "items": made}


# ===========================================================================
# 检索
# ===========================================================================

def retrieve(conn: sqlite3.Connection, *, kp: str = "", limit: int = MAX_INJECT,
             min_delta: float = 0.0) -> list[dict]:
    """取几条经验注入 prompt。

    只取**有效果的**（`outcome_delta > min_delta`）—— 把无效经验讲给模型听，
    等于教它"这么干没用"。
    """
    rows = ra.list_experiences(conn, kp=kp, limit=max(limit * 4, 12))
    useful = [r for r in rows if float(r.get("outcome_delta") or 0) > min_delta]
    return useful[:max(1, int(limit))]


def digest(rows: list[dict]) -> str:
    """压成一行给 prompt（省 token，且不会因为长文本带偏）。"""
    if not rows:
        return ""
    return "；".join(f"{r['situation']}→{r['strategy']}"
                    f"(+{float(r['outcome_delta']):.2f})" for r in rows)


# ===========================================================================
# 小工具
# ===========================================================================

def _situation_text(situation: str, *, llm: Any = None) -> str:
    """困境的人话描述。用预置表，不调模型 —— 描述要稳定，不然同一类困境
    每次蒸馏出来的文字都不一样，检索就失效了。"""
    return SITUATIONS.get(situation, situation)


def _kp_of_unit(conn: sqlite3.Connection, unit_id: str) -> str:
    """取单元的第一个语义 kp（蒸馏只挂一个，避免一条经验散成好几条）。"""
    if not unit_id:
        return ""
    from . import kp_graph

    kps = kp_graph.semantic_kps(conn, unit_id)
    return kps[0] if kps else ""


def _course_of_unit(conn: sqlite3.Connection, unit_id: str) -> str:
    if not unit_id:
        return ""
    from backend.modules.teaching_flow.classroom.store import repo

    unit = repo.get_unit(conn, unit_id)
    return str((unit or {}).get("course_id") or "")


def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text[:limit]


def _str_list(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(x) for x in raw if str(x).strip()]
    if isinstance(raw, str) and raw.strip():
        try:
            val = json.loads(raw)
        except (TypeError, ValueError):
            return [raw]
        return [str(x) for x in val if str(x).strip()] if isinstance(val, list) else []
    return []
