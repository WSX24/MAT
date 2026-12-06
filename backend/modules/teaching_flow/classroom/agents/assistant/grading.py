"""判分（A-01 / A-02 / A-03）。

本模块的分工是硬的，改之前先读：

| 函数 | 用 LLM？ | 为什么 |
|---|---|---|
| `grade_objective` | ❌ | 选择/填空/判断是确定性映射。走 LLM 只会引入不确定性，还会在没 key 时把一条本该 100% 正确的能力降级掉（D1） |
| `extract_points` / `judge_point` | ✅ | 语义匹配确实需要模型 —— 但它们只输出**中间判断**（这个要点命中没有），不输出分数 |
| `compose_score` | ❌ | 分数合成必须确定性：只要 `hit` 定了，分数就定了（D4） |
| `align_steps` / `score_steps` | ❌ | TutorGym 实测：LLM 判学生步骤对错**不如随机**（52~70%）。所以对齐用结构化匹配 |
| `explain_steps` | ✅ | 只在"部分正确"时解释，**不改分** |

一句话：**LLM 只负责判断"有没有这个意思"，分数永远由纯函数算。**
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from . import prompts

#: 判分结论。`suspect` 是"这题本身有问题"——宁可判不知道，也不污染错题本。
VERDICT_CORRECT = "correct"
VERDICT_PARTIAL = "partial"
VERDICT_WRONG = "wrong"
VERDICT_SUSPECT = "suspect"

#: 权重和允许的误差（浮点累加）
_WEIGHT_EPS = 0.01


# ===========================================================================
# 归一化：所有比较都先过这一层
# ===========================================================================

#: 全角 → 半角（只处理字母数字与常见标点）
_WIDTH = str.maketrans({
    "０": "0", "１": "1", "２": "2", "３": "3", "４": "4",
    "５": "5", "６": "6", "７": "7", "８": "8", "９": "9",
    "Ａ": "A", "Ｂ": "B", "Ｃ": "C", "Ｄ": "D", "Ｅ": "E",
    "ａ": "a", "ｂ": "b", "ｃ": "c", "ｄ": "d", "ｅ": "e",
    "＋": "+", "－": "-", "＝": "=",
    "（": "(", "）": ")", "，": ",", "；": ";", "：": ":",
    "．": ".", "　": " ",
})

#: 数学符号统一（**只给表达式用**）。
#: 不能放进 `normalize()`：那里一旦把 `×` 变成 `*`，判断题的"×"（错）
#: 就再也匹配不上了 —— 这个坑让 `_grade_judge` 静默把 × 判成"无法识别"。
_MATH = str.maketrans({"×": "*", "÷": "/", "·": "*", "−": "-", "−": "-"})

#: 填空/简答里可以忽略的标点与空白（中文标点全角半角都算）
_NOISE = re.compile(r"[\s,.;:!?、，。；：！？·…\-—_()（）\[\]【】\"'“”‘’]")

#: 判断题：`answer_key` 的合法写法（含简写）
_TRUE_WORDS = {"对", "正确", "是", "√", "✓", "true", "t", "yes", "y", "1"}
_FALSE_WORDS = {"错", "错误", "否", "×", "✗", "false", "f", "no", "n", "0"}

#: 在学生答案里**找**判定词时只用明确无歧义的（
#: 不能拿 `t` / `y` / `1` 去匹配正文 —— 会把“这题是 1 个答案”误判成“对”）。
_TRUE_TEXT = ("对", "正确", "是", "√", "✓", "true", "yes")
_FALSE_TEXT = ("错", "错误", "否", "×", "✗", "false", "no")


def normalize(text: Any) -> str:
    """全角转半角、去空白与标点、统一小写。用于填空/简答的**粗**比较。"""
    s = unicodedata.normalize("NFKC", str(text or ""))
    s = s.translate(_WIDTH)
    s = _NOISE.sub("", s)
    return s.lower()


def normalize_expr(text: Any) -> str:
    """表达式归一化：保留运算符与括号，只去空白、统一符号、去掉多余的乘号。"""
    s = unicodedata.normalize("NFKC", str(text or ""))
    s = s.translate(_WIDTH).translate(_MATH)
    s = re.sub(r"\s+", "", s)
    s = s.replace("**", "^")          # 幂次写法统一
    return s.lower()


# ===========================================================================
# A-01 客观题（纯函数）
# ===========================================================================

def grade_objective(q: dict, answer: str) -> dict:
    """选择题 / 判断题 / 填空题。返回判分结果，不调 LLM。

    `q['score']` 为满分；对就满分，错就 0 —— 客观题没有部分分。
    """
    qtype = str(q.get("type") or "").lower()
    max_score = _num(q.get("score"), 1.0)
    raw = str(answer or "")

    if not raw.strip():
        return _result(0.0, max_score, VERDICT_WRONG,
                       {"kind": "objective", "reason": "未作答", "expected": _key(q)})

    if qtype == "choice":
        hit = _grade_choice(q, raw)
    elif qtype == "judge":
        hit = _grade_judge(q, raw)
    elif qtype == "fill":
        hit = _grade_fill(q, raw)
    else:
        # 未知题型：不猜。交给上层当 suspect 处理。
        return _result(None, max_score, VERDICT_SUSPECT,
                       {"kind": "objective", "reason": f"不认识的题型：{qtype}"})

    return _result(max_score if hit else 0.0, max_score,
                   VERDICT_CORRECT if hit else VERDICT_WRONG,
                   {"kind": "objective", "expected": _key(q), "hit": hit})


def _grade_choice(q: dict, answer: str) -> bool:
    """选择题：取学生答案里第一个字母/数字当选项，与 answer_key 比。"""
    key = normalize(_key(q)).upper()
    if not key:
        return False
    # 学生可能答 "B" / "b." / "选B" / "答案是B"
    m = re.search(r"[A-Za-z0-9]", normalize(answer).upper())
    return bool(m) and m.group(0) == key[:1]


def _grade_judge(q: dict, answer: str) -> bool:
    """判断题：对/错的各种写法都认。"""
    key = normalize(_key(q))
    stu = normalize(answer)
    if not stu:
        return False
    want_true = key in _TRUE_WORDS
    want_false = key in _FALSE_WORDS
    if not (want_true or want_false):
        return False
    got_true = any(w in stu for w in _TRUE_TEXT)
    got_false = any(w in stu for w in _FALSE_TEXT)
    if got_true and not got_false:
        return want_true
    if got_false and not got_true:
        return want_false
    return False


def _grade_fill(q: dict, answer: str) -> bool:
    """填空题：answer_key 支持多个可接受答案（`|` 或 `/` 分隔），也可用 rubric 的 aliases。"""
    stu = normalize(answer)
    if not stu:
        return False
    for cand in _accepted_fills(q):
        if normalize(cand) == stu:
            return True
    # 学生答案包含标准答案（且标准答案足够长）也算对：避免"叶绿体（ chloroplast ）"被判错
    for cand in _accepted_fills(q):
        n = normalize(cand)
        if len(n) >= 2 and n in stu:
            return True
    return False


def _accepted_fills(q: dict) -> list[str]:
    out: list[str] = []
    key = _key(q)
    if key:
        out.extend(p for p in re.split(r"[|/]", key) if p.strip())
    for point in _rubric(q):
        for alias in point.get("aliases") or []:
            if str(alias).strip():
                out.append(str(alias))
    return out


# ===========================================================================
# A-02 主观题：抽取 → 逐点判定 → 确定性合成
# ===========================================================================

def extract_points(answer: str, *, max_points: int = 5) -> list[str]:
    """把学生答案压成 2~5 条候选要点（**不调 LLM 的兜底实现**）。

    生产走 `extract_points_llm()`；这里保留一个规则版，
    让"没有 key"时判分仍能跑（降级而不是 500）。
    """
    text = str(answer or "").strip()
    if not text:
        return []
    # 按句末标点切，去掉过短的碎片
    parts = [p.strip() for p in re.split(r"[。；;!?\n]+", text) if len(p.strip()) >= 4]
    if not parts:
        parts = [text]
    # 太长就截断（要点本来就该短）
    return [p[:60] for p in parts[:max_points]]


def judge_point_rule(point: dict, candidates: list[str]) -> dict:
    """逐点判定的**规则兜底**：要点文本或其别名是否出现在候选里。

    真实语义匹配由 LLM 做；这里保证无 key 时也能给出一个可解释的结果。
    """
    needles = [normalize(point.get("text"))]
    needles += [normalize(a) for a in (point.get("aliases") or [])]
    needles = [n for n in needles if len(n) >= 2]
    hay = normalize(" ".join(candidates))
    for n in needles:
        if n and n in hay:
            return {"point_id": point.get("id"), "hit": True, "confidence": 0.6,
                    "evidence": _find_snippet(n, candidates), "judged_by": "rule"}
    return {"point_id": point.get("id"), "hit": False, "confidence": 0.5,
            "evidence": "", "judged_by": "rule"}


def compose_score(point_hits: list[dict], rubric: list[dict], *, max_score: float) -> dict:
    """**纯函数**：把逐点判定合成总分。

    `score = Σ(weight_i × hit_i) × max_score`

    只要 `hit` 定了，分数就一定 —— 不允许 LLM 直接给总分（D4）。
    权重和不是 1 时**归一化**并在 detail 里记一笔（数据问题要看得见，但不能让分数超满分）。
    """
    if not rubric:
        return _result(None, max_score, VERDICT_SUSPECT,
                       {"kind": "short", "reason": "这道题没有 rubric，无法判分"})

    weights = [_num(p.get("weight"), 0.0) for p in rubric]
    total_w = sum(weights)
    normalized = False
    if total_w <= 0:
        # 权重全 0 / 缺失：均分（仍然确定性）
        weights = [1.0 / len(rubric)] * len(rubric)
        normalized = True
        total_w = 1.0
    elif abs(total_w - 1.0) > _WEIGHT_EPS:
        weights = [w / total_w for w in weights]
        normalized = True
        total_w = 1.0

    hits_by_id = {str(h.get("point_id")): h for h in point_hits or []}
    got = 0.0
    detail_points: list[dict] = []
    for point, weight in zip(rubric, weights):
        pid = str(point.get("id"))
        hit = hits_by_id.get(pid, {})
        got_one = bool(hit.get("hit"))
        if got_one:
            got += weight
        detail_points.append({
            "point_id": pid,
            "text": point.get("text", ""),
            "weight": round(weight, 4),
            "hit": got_one,
            "evidence": hit.get("evidence", ""),
            "judged_by": hit.get("judged_by", ""),
        })

    ratio = max(0.0, min(1.0, got / total_w)) if total_w else 0.0
    score = round(ratio * max_score, 2)
    verdict = (VERDICT_CORRECT if ratio >= 0.999
               else VERDICT_WRONG if ratio <= 0.0
               else VERDICT_PARTIAL)
    return _result(score, max_score, verdict, {
        "kind": "short",
        "ratio": round(ratio, 4),
        "points": detail_points,
        "weights_normalized": normalized,
    })


# ===========================================================================
# A-02 的 LLM 路径：一次调用判全部要点
# ===========================================================================

#: 模型漏判时怎么补：**逐点回落到规则**，并标 `judged_by="rule_fallback"`。
#: 不默认给分、也不默认判错 —— 那是我们无权做的判断。
JUDGED_BY_LLM = "llm"
JUDGED_BY_RULE = "rule"
JUDGED_BY_FALLBACK = "rule_fallback"


async def judge_points_llm(rubric: list[dict], answer: str, *, llm: Any) -> list[dict]:
    """用模型逐点判定（**一次调用**，不是每点一次）。

    返回 `[{point_id, hit, confidence, evidence, judged_by}]`。

    三种情况逐点兜底：
    * 模型漏判某个要点 → 用规则判（`rule_fallback`）
    * 模型返回非法 JSON → 全部用规则（调用方会看到 `degraded`）
    * 模型给了 evidence 但 hit 缺失 → 当未命中，并保留 evidence 供排查
    """
    if not rubric:
        return []
    raw = await llm.chat(prompts.prompt_judge_points(rubric=rubric, answer=answer),
                         json_mode=True, max_tokens=600, temperature=0)
    parsed = _parse_hits(raw)

    by_id = {str(h.get("point_id")): h for h in parsed}
    out: list[dict] = []
    for point in rubric:
        pid = str(point.get("id"))
        got = by_id.get(pid)
        if got is None:
            rule = judge_point_rule(point, extract_points(answer))
            out.append({**rule, "judged_by": JUDGED_BY_FALLBACK,
                        "note": "模型漏判，规则兜底"})
            continue
        out.append({
            "point_id": pid,
            "hit": bool(got.get("hit")),
            "confidence": 0.9 if got.get("evidence") else 0.7,
            "evidence": str(got.get("evidence") or "")[:120],
            "judged_by": JUDGED_BY_LLM,
        })
    return out


def _parse_hits(raw: Any) -> list[dict]:
    """解析模型的 JSON。容错：```json 围栏、顶层数组、单对象。"""
    import json

    text = str(raw or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return []
    if isinstance(data, dict):
        data = data.get("hits") or data.get("points") or []
    if not isinstance(data, list):
        return []
    return [h for h in data if isinstance(h, dict) and h.get("point_id")]


async def grade_short_async(q: dict, answer: str, *, llm: Any = None) -> dict:
    """A-02 的异步路径：模型判定 → **纯函数合成**。

    模型不可用 / 返回垃圾 → 回落规则（`degraded=1`），绝不 500。
    """
    max_score = _num(q.get("score"), 1.0)
    rubric = _rubric(q)
    if not rubric:
        return _result(None, max_score, VERDICT_SUSPECT,
                       {"kind": "short", "reason": "这道题没有 rubric，无法判分"})

    if llm is None:
        return grade_short(q, answer, llm=None)

    try:
        hits = await judge_points_llm(rubric, answer, llm=llm)
    except Exception:
        return grade_short(q, answer, llm=None)

    if not hits:
        return grade_short(q, answer, llm=None)

    result = compose_score(hits, rubric, max_score=max_score)
    # 有任一要点是规则兜底的，就算降级 —— 学生看到的分数质量不同，要标出来
    result["degraded"] = any(h.get("judged_by") == JUDGED_BY_FALLBACK for h in hits)
    return result


async def grade_question_async(q: dict, answer: str, *, llm: Any = None) -> dict:
    """异步统一入口。客观题与步骤题仍然**同步、不调模型**。"""
    qtype = str(q.get("type") or "").lower()
    if qtype in ("choice", "judge", "fill"):
        return grade_objective(q, answer)
    if qtype == "calc":
        step_model = _step_model(q)
        if step_model:
            return score_steps(align_steps(step_model, answer), step_model)
        return await grade_short_async(q, answer, llm=llm)
    if qtype in ("short", "essay", ""):
        return await grade_short_async(q, answer, llm=llm)
    return _result(None, _num(q.get("score"), 1.0), VERDICT_SUSPECT,
                   {"kind": qtype, "reason": f"不认识的题型：{qtype}"})


# ===========================================================================
# A-03 步骤分：先对齐（确定性），再解释（LLM）
# ===========================================================================

#: 学生答案里用作"一行一步"的分隔符
_STEP_SPLIT = re.compile(r"[\n;；]|(?<=[。.])")


def align_steps(step_model: dict, answer: str) -> list[dict]:
    """把学生作答的行对齐到参考步骤。**纯函数，不用 LLM。**

    为什么不用 LLM：TutorGym（arXiv 2505.01563）实测，当前模型判学生
    "这一步对不对"**不如随机**（标注错误步骤的正确率 ~50%，
    下一步动作 52~70%）。所以对齐只做确定性匹配，LLM 只负责解释。

    **三趟匹配**（顺序很重要）：
    1. 归一化后完全相等
    2. 一方包含另一方（长的那方长度 >= 3）
    3. 等号右边的结果相等（兼容 `=2x-2` 这种省略写法）

    为什么要分趟：单趟会误配 —— `y=-1` 和 `f(1)=-1` 的右值都是 `-1`，
    单趟时先遍历到哪个步骤就吃掉哪行，结果是“只写了答案”被当成“求出了切点”。
    先让精确匹配把该配的配完，再考虑宽松规则。

    返回 `[{step_id, status, matched, score}]`，`status ∈ ok|wrong|missing`。
    """
    steps = list((step_model or {}).get("steps") or [])
    lines = [ln.strip() for ln in _STEP_SPLIT.split(str(answer or "")) if ln.strip()]
    used: set[int] = set()
    matched: dict[str, int] = {}

    for strategy in (_match_exact, _match_contains, _match_rhs):
        for step in steps:
            sid = str(step.get("id"))
            if sid in matched:
                continue
            idx = strategy(str(step.get("expect") or ""), lines, used)
            if idx is not None:
                matched[sid] = idx
                used.add(idx)

    out: list[dict] = []
    for step in steps:
        sid = str(step.get("id"))
        if sid in matched:
            idx = matched[sid]
            out.append({"step_id": step.get("id"), "status": "ok",
                        "matched": lines[idx], "score": _num(step.get("score"), 0.0)})
            continue
        # 没配上：有“看起来在算这一步”的剩余行就算 wrong（写了但写错），否则 missing
        near = _match_label(str(step.get("expect") or ""), lines, used)
        if near is None:
            out.append({"step_id": step.get("id"), "status": "missing",
                        "matched": "", "score": 0.0})
        else:
            used.add(near)
            out.append({"step_id": step.get("id"), "status": "wrong",
                        "matched": lines[near], "score": 0.0})
    return out


def score_steps(step_align: list[dict], step_model: dict) -> dict:
    """**纯函数**：把对齐结果合成步骤分。

    `ok` 拿该步满分，`wrong` / `missing` 拿 0。
    **多写的行不扣分**（鼓励学生写过程），但会记在 `extra` 里。
    """
    steps = list((step_model or {}).get("steps") or [])
    max_score = _num((step_model or {}).get("score"), 0.0) or sum(
        _num(s.get("score"), 0.0) for s in steps)
    if not steps:
        return _result(None, max_score, VERDICT_SUSPECT,
                       {"kind": "steps", "reason": "这道题没有 step_model，无法判分"})

    got = sum(_num(a.get("score"), 0.0) for a in step_align or []
              if a.get("status") == "ok")
    # 防呆：步骤分之和超过满分时按比例压回（数据问题，不让学生拿超分）
    raw_sum = sum(_num(s.get("score"), 0.0) for s in steps)
    if raw_sum > max_score > 0:
        got = got * max_score / raw_sum

    got = round(min(got, max_score), 2)
    ratio = got / max_score if max_score else 0.0
    verdict = (VERDICT_CORRECT if ratio >= 0.999
               else VERDICT_WRONG if ratio <= 0.0
               else VERDICT_PARTIAL)
    ok_count = sum(1 for a in step_align or [] if a.get("status") == "ok")
    return _result(got, max_score, verdict, {
        "kind": "steps",
        "ratio": round(ratio, 4),
        "steps": step_align,
        "ok_count": ok_count,
        "total_steps": len(steps),
    })


def _match_exact(expect: str, lines: list[str], used: set[int]) -> int | None:
    target = normalize_expr(expect)
    if not target:
        return None
    for i, line in enumerate(lines):
        if i not in used and normalize_expr(line) == target:
            return i
    return None


def _match_contains(expect: str, lines: list[str], used: set[int]) -> int | None:
    target = normalize_expr(expect)
    if len(target) < 3:
        return None
    for i, line in enumerate(lines):
        if i in used:
            continue
        cur = normalize_expr(line)
        if not cur:
            continue
        if target in cur or (len(cur) >= 3 and cur in target):
            return i
    return None


def _match_rhs(expect: str, lines: list[str], used: set[int]) -> int | None:
    """等号右边相等（兼容 `f'(1)=0` vs `=0` / `0` 这种省略写法）。"""
    target = normalize_expr(expect)
    if "=" not in target:
        return None
    target_rhs = target.split("=")[-1]
    if len(target_rhs) < 2:
        return None
    for i, line in enumerate(lines):
        if i in used:
            continue
        cur = normalize_expr(line)
        if not cur:
            continue
        cur_rhs = cur.split("=")[-1] if "=" in cur else cur
        if cur_rhs == target_rhs:
            return i
    return None


def _match_label(expect: str, lines: list[str], used: set[int]) -> int | None:
    """只比等号左边（`f(1)` / `y`）：用于把未配上的步骤标成 wrong 而不是 missing。"""
    label = _label(expect)
    if len(label) < 2:
        return None
    for i, line in enumerate(lines):
        if i in used:
            continue
        if _label(line) == label:
            return i
    return None


def _label(expr: str) -> str:
    cur = normalize_expr(expr)
    return cur.split("=")[0] if "=" in cur else ""


# ===========================================================================
# 统一入口
# ===========================================================================

def grade_question(q: dict, answer: str, *, llm: Any = None,
                   extracted: list[str] | None = None) -> dict:
    """按题型分派。**同步**：需要 LLM 的路径由调用方先抽好要点再进来。

    `llm` 与 `extracted` 二选一：
    * 不传 `llm` → A-02 走规则兜底（无 key 也能判，`degraded=1`）；
    * 传了 `extracted` → 用调用方（异步）抽好的候选要点。
    """
    qtype = str(q.get("type") or "").lower()

    if qtype in ("choice", "judge", "fill"):
        return grade_objective(q, answer)

    max_score = _num(q.get("score"), 1.0)

    if qtype == "calc":
        step_model = _step_model(q)
        if not step_model:
            # 没有步骤模型 → 退回要点匹配（有 rubric 的话）
            return grade_short(q, answer, llm=llm, extracted=extracted)
        aligned = align_steps(step_model, answer)
        return score_steps(aligned, step_model)

    if qtype in ("short", "essay", ""):
        return grade_short(q, answer, llm=llm, extracted=extracted)

    return _result(None, max_score, VERDICT_SUSPECT,
                   {"kind": qtype, "reason": f"不认识的题型：{qtype}"})


def grade_short(q: dict, answer: str, *, llm: Any = None,
                extracted: list[str] | None = None) -> dict:
    """A-02 的同步编排：候选要点 → 逐点判定 → 确定性合成。

    LLM 路径在 `async_grade_short()` 里（S2 接）；S1 用规则兜底保证链路可跑。
    """
    max_score = _num(q.get("score"), 1.0)
    rubric = _rubric(q)
    if not rubric:
        return _result(None, max_score, VERDICT_SUSPECT,
                       {"kind": "short", "reason": "这道题没有 rubric，无法判分"})

    candidates = extracted if extracted is not None else extract_points(answer)
    hits = [judge_point_rule(p, candidates) for p in rubric]
    result = compose_score(hits, rubric, max_score=max_score)
    result["degraded"] = extracted is None
    return result


# ===========================================================================
# 小工具
# ===========================================================================

def _key(q: dict) -> str:
    return str(q.get("answer_key") or "").strip()


def _rubric(q: dict) -> list[dict]:
    return _as_list(q.get("rubric"))


def _step_model(q: dict) -> dict:
    raw = q.get("step_model")
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        import json
        try:
            val = json.loads(raw)
            return val if isinstance(val, dict) else {}
        except (TypeError, ValueError):
            return {}
    return {}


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


def _num(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _find_snippet(needle: str, candidates: list[str]) -> str:
    for c in candidates:
        if needle in normalize(c):
            return c[:60]
    return ""


def _result(score, max_score: float, verdict: str, detail: dict) -> dict:
    return {
        "score": None if score is None else round(float(score), 2),
        "max_score": round(float(max_score), 2),
        "verdict": verdict,
        "detail": detail,
        "degraded": False,
    }
