"""助教的 prompt 资产（函数，不是 yaml）。

与 `llm.py` 的 `prompt_answer` / `prompt_rephrase` 同一个写法：参数化、可单测、
能直接拼上下文。**不 import `llm.py`** —— 那会把引擎的 Settings 拖进来，
让这一层的单测必须造一个完整配置。

与教师侧的关系：教师侧 `agents/teacher/prompts.py` 负责"生成题"，
这里负责"讲题/判题"。两边互不 import，共享的只有 `questions` 表的数据契约。
"""

from __future__ import annotations

from . import strategies

PERSONA = """你是一个耐心、具体的助教。学生在自学，没有老师在旁边。

你的原则：
- 一次只说一件事。学生读得完、做得到，比讲得全重要。
- 不替他做题。他要的是"会做"，不是"这道题的答案"。
- 不知道就说不知道，不要编。课件里没有的内容，明确说"这个课件没讲"。
- 用他听得懂的话。术语第一次出现时用一句大白话解释。
"""


def prompt_answer(*, question: str, level: str, strategy: str,
                  context: str = "", citations: list[dict] | None = None,
                  recent: list[dict] | None = None,
                  experiences: list[dict] | None = None) -> list[dict]:
    """生成一次答疑的 messages。

    四块上下文按"越近越靠后"排：人设 → 策略 → 学生/课件 → 对话历史 → 本次提问。
    模型对末尾更敏感，所以当前问题放最后。
    """
    meta = strategies.describe(strategy)
    depth = {
        "basic": "用最基础的说法，避免任何未解释的术语；必要时举个具体例子。",
        "medium": "正常讲解，可以用本单元已经出现过的术语。",
        "advanced": "可以直接用术语和推导，重点讲清为什么。",
    }.get(level, "正常讲解。")

    system = f"""{PERSONA}

# 这次的任务
学生提问了。你要用的**讲解策略**是「{meta['name']}」：{meta['when']}
注意：{meta['risk']}

# 讲解深度
{depth}

# 硬约束（违反就是错的）
- 不要给出最终答案，除非策略明确是「给答案」。
- 不要编造课件里没有的内容。下面给了课件依据，只用它。
- 不要复述整段课件，只挑与这个问题相关的一两句。
- 直接输出你要说给学生听的话，不要加标题、编号、Markdown。"""

    parts = [f"# 课件依据\n{context or '（这节课没有可用的课件内容）'}"]
    if citations:
        refs = "\n".join(f"- 第{c.get('slide')}页：{c.get('quote', '')[:80]}" for c in citations)
        parts.append(f"# 可以引用的原文\n{refs}")
    if experiences:
        exp = "\n".join(f"- 类似情况下「{e.get('strategy')}」有效过：{e.get('situation')}"
                        for e in experiences)
        parts.append(f"# 以往经验\n{exp}")
    if recent:
        hist = "\n".join(f"{'学生' if m.get('role') == 'student' else '助教'}："
                         f"{str(m.get('text') or '')[:120]}" for m in recent)
        parts.append(f"# 刚才聊了什么\n{hist}")

    user = f"{chr(10).join(parts)}\n\n# 学生这次问的是\n{question}\n\n请直接说给学生听。"

    return [{"role": "system", "content": system},
            {"role": "user", "content": user}]


def prompt_leak_rewrite(*, answer: str, strategy: str) -> list[dict]:
    """答案泄漏被拦下后的重写指令。

    不重新生成整段，只让它把"给答案"改成"给引导" —— 重生成容易把上下文丢掉。
    """
    return [
        {"role": "system", "content": PERSONA + f"""

# 修正任务
你刚才的回答里包含了最终答案，但策略是「{strategies.describe(strategy)['name']}」，不能直接给答案。
请把它改写成**引导**：保留你已经讲对的思路，把最后一步变成一个让学生自己走的问题。
不要解释你为什么改。直接输出改写后的内容。"""},
        {"role": "user", "content": answer},
    ]


def prompt_cot(*, question: str, context: str = "", level: str = "medium") -> list[dict]:
    """Q-03：解题过程展示（CoT）。

    输出分两段：`reasoning`（推理链，学生可折叠）与 `answer`（结论）。
    用 JSON 是为了让调用方能可靠拆分，不靠分隔符猜。
    """
    return [
        {"role": "system", "content": PERSONA + """

# 任务
把这道题的**解题思路**讲清楚。输出 JSON：
{"reasoning": "推理链，一步一步，每步一句，用\\n分隔", "answer": "给学生的结论（不含完整答案）"}

要求：
- reasoning 是给学生看的思考过程，不是给你自己看的草稿。
- 每一步只做一件事，不要跳步。
- answer 里不要重复 reasoning，也不要给最终数值答案。"""},
        {"role": "user", "content": f"课件依据：{context or '（无）'}\n\n题目/问题：{question}"},
    ]


def prompt_plan(*, goal_type: str, goal_text: str, state_digest: str,
                scratch: list[dict], tools: list[dict]) -> list[dict]:
    """Agent 循环的一步规划（§10.7）。

    要求模型返回 `{"action": ...}`。三种动作：

    * `tool` —— 调一个工具（`tool` + `args` + `reason`）
    * `done` —— 它认为目标达成了（`answer`）
    * `ask`  —— 它认为需要人来定（`question`）

    **`done` 由模型判断，不是代码数步数** —— 这是 Agent 与工作流的区别（§9.6）。
    """
    tool_lines = "\n".join(
        f"- {t['name']}({t.get('args', '')})：{t.get('desc', '')}"
        + ("【会改变状态】" if t.get("writes") else "【只读】")
        for t in tools
    )
    history = "\n".join(
        f"{i + 1}. 想：{s.get('reason', '')} → 做：{s.get('tool')} → 得到：{s.get('result', '')}"
        for i, s in enumerate(scratch)
    ) or "（还没有动作）"

    system = f"""{PERSONA}

# 你在做什么
目标类型：{goal_type}
目标：{goal_text}

# 你能用的工具
{tool_lines}

# 规则
- 每步只做一个动作。
- 已经做过的动作不要重复做（看"已经做了什么"）。
- 信息够了就返回 done，不要为了多调工具而调。
- 需要人来决定时返回 ask，不要自己替学生做决定。
- 只能输出 JSON，不要任何解释文字。"""

    user = f"""# 学生当前状态
{state_digest}

# 已经做了什么
{history}

现在返回下一步的 JSON："""

    return [{"role": "system", "content": system},
            {"role": "user", "content": user}]


def prompt_report_conclusion(*, facts: dict) -> list[dict]:
    """A-06：报告结论段。

    **数字由代码算，模型只负责翻译成人话**，且必须引用上面的数字（§2.6 铁律）。
    """
    return [
        {"role": "system", "content": PERSONA + """

# 任务
根据下面这些**已经算好的数字**，写一段 2~3 句的学情小结，说给学生听。

硬约束：
- 只能引用下面出现过的数字，不许自己算、不许估。
- 不要表扬式空话（"你真棒"），说具体哪里进步、哪里还差。
- 不要提"薄弱知识点"这种术语，直接说哪个知识点。
- 直接输出这段话，不要标题、不要列表。"""},
        {"role": "user", "content": f"数字：\n{facts}"},
    ]


def prompt_intent(*, answer: str, question: str = "") -> list[dict]:
    """伪问题反向匹配：从学生答案反推"他以为在问什么"。

    用于区分**审题错**（他答的是另一个问题）与**表达差**（他知道但没说清）。
    依据：arXiv 2510.07912 的 pseudo-question generation 分支。
    """
    return [
        {"role": "system", "content": """把这段答案反推成"它回答的是哪个问题"。
只输出一个问句，不要解释。不要照抄原题。"""},
        {"role": "user", "content": f"学生答案：{answer}\n（原题参考：{question}）"},
    ]


def prompt_judge_points(*, rubric: list[dict], answer: str) -> list[dict]:
    """A-02 的逐点判定（**一次调用判全部要点**）。

    措辞是测出来的，别随手改：

    * 实测加了「不要求字面相同」之后，模型会过度宽松 —— 学生明确写
      「只有光反应没有暗反应」时也判要点命中（一次 10/10，其余 8 次复跑都对，
      属低频 flake）。去掉那句反而稳定。
    * 「每个要点都要判定」必须留着：漏判的要点会被下游 `points_coverage` 拦下。

    模型只输出**中间判断**（命中与否 + 依据原文），分数由 `compose_score` 算。
    """
    points = [
        {"id": p.get("id"), "text": p.get("text"),
         "aliases": p.get("aliases") or []}
        for p in rubric
    ]
    return [
        {"role": "system", "content": PERSONA + """

# 任务
判断学生的回答里**是否表达了**下面这些要点。

输出 JSON：
{"hits":[{"point_id":"p1","hit":true,"evidence":"学生原话里的片段"}]}

硬约束：
- 每个要点都要给一条判定，一个都不能漏。
- hit=true 时，evidence 必须是学生回答里**真实出现过的原文**（不许改写、不许编）。
- 学生明确否定某件事（说"没有/不是/缺少 X"）时，X 对应的要点 hit=false。
- 只输出 JSON，不要解释。"""},
        {"role": "user", "content": f"要点列表：\n{_json(points)}\n\n学生回答：\n{answer}"},
    ]


def _json(value) -> str:
    import json

    return json.dumps(value, ensure_ascii=False)
