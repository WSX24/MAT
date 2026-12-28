"""答疑策略：显式枚举 + 约束。

为什么不能"让模型自由发挥"
--------------------------
导师策略预测的研究（BEA 2025, arXiv 2507.06910）发现：即使 SOTA 模型也很难预测
导师下一步该用什么策略，而**策略选择与学习成效强相关**。也就是说，策略是专业判断，
不是措辞问题 —— 交给模型自由生成，它大概率会退化成"把答案讲一遍"。

所以策略是**枚举**，模型只能在 `allowed_strategies()` 给的集合里挑。
约束本身是确定性的（看作答次数、连错次数、情绪），不靠模型自觉。
"""

from __future__ import annotations

#: 策略枚举。`when` 是给人看的说明，`risk` 是"用错了会怎样"。
STRATEGIES: dict[str, dict] = {
    "diagnose": {
        "name": "定位",
        "when": "还不知道他卡在哪，先问一两个问题把范围缩小",
        "risk": "问太多会让学生觉得在被考，两问以内",
    },
    "hint": {
        "name": "提示",
        "when": "他方向对但差一步",
        "risk": "同一招连用两次就没用了，第三次必须换",
    },
    "socratic": {
        "name": "引导",
        "when": "他有基础，只是没把两件事连起来",
        "risk": "问题太难会直接劝退；一次只问一个问题",
    },
    "simplify": {
        "name": "简化",
        "when": "概念太抽象，或数字太大吓人",
        "risk": "简化过头会让他以为原题很简单",
    },
    "worked_example": {
        "name": "示范",
        "when": "他连第一步都不知道怎么下笔",
        "risk": "讲成完整答案就变成代做，必须留最后一步给他",
    },
    "encourage": {
        "name": "接情绪",
        "when": "他表达挫败/烦躁，或明显在放弃",
        "risk": "空喊加油没用，必须给一个门槛更低的具体动作",
    },
    "give_answer": {
        "name": "给答案",
        "when": "他已经认真试过两次以上，且明确要求",
        "risk": "**产品红线**：默认不允许，必须同时满足两个条件",
    },
}

#: 默认优先级（`auto` 策略下按这个顺序挑第一个被允许的）
_PRIORITY = ("diagnose", "socratic", "hint", "simplify", "worked_example", "encourage")

#: 给答案的门槛：至少认真试过几次
GIVE_ANSWER_MIN_ATTEMPTS = 2


def allowed_strategies(state: dict) -> list[str]:
    """当前情境下允许的策略（有序）。

    `state` 用到的字段（都可缺省）：

    | 字段 | 含义 |
    |---|---|
    | `attempts` | 这道题已经作答过几次 |
    | `wrong_streak` | 连续答错几次（同 kp） |
    | `asked_for_answer` | 学生是否明确索要答案 |
    | `negative_emotion` | 是否表达挫败/烦躁 |
    """
    attempts = _int(state.get("attempts"))
    wrong_streak = _int(state.get("wrong_streak"))
    asked = bool(state.get("asked_for_answer"))
    negative = bool(state.get("negative_emotion"))

    out = list(_PRIORITY)

    # 情绪优先：先接住，再讲内容
    if negative:
        out = ["encourage"] + [s for s in out if s != "encourage"]

    # 连错两次：`hint` 已经失效，必须换招（§9.3 决策点 D-a 的镜像）
    if wrong_streak >= 2:
        out = [s for s in out if s != "hint"]

    # 一次都没作答过：不给答案（否则就是代做）
    if attempts < GIVE_ANSWER_MIN_ATTEMPTS or not asked:
        out = [s for s in out if s != "give_answer"]
    else:
        out.append("give_answer")

    return out


def pick_strategy(state: dict, *, requested: str = "") -> str:
    """选一个策略：请求的合法就用它，否则按优先级取第一个允许的。

    返回的永远是 `allowed_strategies()` 里的值 —— 调用方不用再校验一遍。
    """
    allowed = allowed_strategies(state)
    if requested and requested in allowed:
        return requested
    return allowed[0] if allowed else "hint"


def describe(strategy: str) -> dict:
    return STRATEGIES.get(strategy, {"name": strategy, "when": "", "risk": ""})


def as_list() -> list[dict]:
    """`GET /qa/strategies` 的响应体。"""
    return [{"id": key, **meta} for key, meta in STRATEGIES.items()]


def _int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0
