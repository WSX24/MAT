"""助教 Agent 的循环（§9.6 / §10.7）。

与"对话 LLM"的差别全在这个文件里：

| 工作流 | 本文件 |
|---|---|
| 代码数到第 N 步就收尾 | **模型返回 `done` 才算完** |
| 出错就一路往下跑 | **写操作过 verifier，失败回滚** |
| 没答案就编一个 | **有 `ask` 出口，敢说"我不知道"** |
| 预算无限 | **步数/token 有上限，超了诚实交代** |
| 出问题只能猜 | **每一步落 `agent_traces`** |

⚠️ 这里**不用 `llm.verify`** —— 那是被点名的反模式（§10.3）。
校验一律走 `verifiers` 的纯函数表，外部可判定。
"""

from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import dataclass, field
from typing import Any

from backend.modules.teaching_flow.classroom.store import repo_assistant as ra

from . import prompts, tools
from ._sql import transaction
from .verifiers import run_verifiers

log = logging.getLogger("classroom.agents.agent")

#: 一次 run 最多几步（预算自觉，§9.2 构件 5）
DEFAULT_MAX_STEPS = 6

#: 同一步重复调同一个工具的次数上限（防打转）
MAX_SAME_TOOL = 2


@dataclass
class Goal:
    """目标。**`done_when` 是给模型看的完成判据**，不是给代码判的。"""

    type: str
    text: str
    done_when: str = ""
    question_id: str = ""
    kp: str = ""


@dataclass
class Step:
    reason: str
    tool: str
    args: dict = field(default_factory=dict)
    result: str = ""
    ok: bool = True
    rolled_back: bool = False
    verify: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"reason": self.reason, "tool": self.tool,
                "args_digest": _short(self.args), "result": self.result,
                "ok": self.ok, "rolled_back": self.rolled_back,
                "verify": self.verify}


class AssistantAgent:
    """一个角色，两种模式（§9.5）。

    `mode="tutor"` —— 答疑/溯源，工具全开，允许推题；
    `mode="grader"` —— 判分，工具子集更窄，不推题。

    对外仍是一个「助教」：共享记忆（`weak_points`/`mistakes`）与工具面的大部分，
    只切约束。
    """

    def __init__(self, *, llm: Any, conn: sqlite3.Connection, profile_id: str,
                 mode: str = "tutor", unit_id: str = "",
                 max_steps: int = DEFAULT_MAX_STEPS):
        self.llm = llm
        self.conn = conn
        self.profile_id = profile_id
        self.mode = mode
        self.unit_id = unit_id
        self.max_steps = max_steps

    # ---------------------------------------------------------------- 主循环
    async def run(self, goal: Goal) -> dict:
        """跑一次。返回 `{outcome, answer, steps, trace_id, degraded}`。

        `outcome ∈ done | escalate | partial` —— 三种都是**正常结果**，
        没有一种是"出错"。`partial` 是"预算用完了但没做完"，要说实话。
        """
        scratch: list[Step] = []
        ctx = {"conn": self.conn, "profile_id": self.profile_id,
               "unit_id": self.unit_id, "mode": self.mode}
        state_digest = self._state_digest(goal)
        outcome = "partial"
        answer = ""
        degraded = False
        seen: dict[str, int] = {}

        for _ in range(self.max_steps):
            try:
                plan = await self._plan(goal, state_digest, scratch)
            except Exception as exc:              # 没 key / 超时
                log.warning("规划失败 goal=%s err=%s: %s", goal.type,
                            type(exc).__name__, exc)
                degraded = True
                outcome = "escalate"
                answer = ("讲解服务暂时不可用，我只能先给你课件里的原文。"
                          "稍后再试一次，我应该能讲得更细。")
                break

            action = plan.get("action")

            if action == "done":
                outcome = "done"
                answer = str(plan.get("answer") or "").strip()
                break

            if action == "ask":
                outcome = "escalate"
                answer = str(plan.get("question") or "").strip()
                break

            name = str(plan.get("tool") or "")
            args = plan.get("args") if isinstance(plan.get("args"), dict) else {}
            step = Step(reason=str(plan.get("reason") or ""), tool=name, args=args)

            # 防打转：同一个工具反复调，说明它没找到信息
            seen[name] = seen.get(name, 0) + 1
            if seen[name] > MAX_SAME_TOOL:
                step.ok = False
                step.result = "同一工具调用次数过多，已跳过"
                scratch.append(step)
                continue

            self._execute(ctx, step, goal)
            scratch.append(step)
            state_digest = self._state_digest(goal)   # 每轮重读世界

        trace_id = ra.add_trace(
            self.conn, profile_id=self.profile_id, mode=self.mode,
            goal_type=goal.type, goal_text=goal.text,
            steps=[s.as_dict() for s in scratch], outcome=outcome,
            budget_used=len(scratch), budget_max=self.max_steps,
        )
        self.conn.commit()

        if not answer:
            answer = self._fallback_answer(scratch)
        return {"outcome": outcome, "answer": answer, "steps": [s.as_dict() for s in scratch],
                "trace_id": trace_id, "degraded": degraded}

    # ---------------------------------------------------------------- 单步
    def _execute(self, ctx: dict, step: Step, goal: Goal) -> None:
        """执行一个工具；写工具包事务 + 校验，失败回滚。"""
        tool = tools.TOOLS.get(step.tool)
        if tool is None:
            step.ok = False
            step.result = f"没有这个工具：{step.tool}"
            return

        if not tool.writes:
            result = tools.dispatch(ctx, step.tool, step.args)
            step.ok = bool(result.get("ok", True))
            step.result = tools.digest(result)
            return

        # 写操作：事务 + 外部校验 + 回滚
        try:
            with transaction(self.conn):
                result = tools.dispatch(ctx, step.tool, step.args)
                if not result.get("ok"):
                    step.ok = False
                    step.result = tools.digest(result)
                    raise _Rollback()
                if tool.verify:
                    check = run_verifiers(tool.verify, result,
                                          self._verify_state(goal, result))
                    step.verify = check["results"]
                    if not check["ok"]:
                        step.ok = False
                        step.rolled_back = True
                        step.result = "校验未通过，已回滚：" + "；".join(
                            r["why"] for r in check["results"] if not r["ok"])
                        raise _Rollback()
                step.ok = True
                step.result = tools.digest(result)
        except _Rollback:
            pass
        except Exception as exc:
            step.ok = False
            step.rolled_back = True
            step.result = f"{type(exc).__name__}: {exc}"

    def _verify_state(self, goal: Goal, result: dict) -> dict:
        """verifier 需要的上下文。"""
        state: dict[str, Any] = {"conn": self.conn, "profile_id": self.profile_id,
                                 "question": ra.get_question(self.conn, goal.question_id)
                                 if goal.question_id else {}}
        if "result" in result:
            state["question"] = ra.get_question(
                self.conn, (result.get("result") or {}).get("question_id")
                or goal.question_id) or state.get("question") or {}
        if "assignment_id" in result:
            state["question_ids"] = (ra.get_assignment(self.conn, result["assignment_id"])
                                     or {}).get("question_ids") or []
        if goal.question_id:
            rows = ra.list_submissions(self.conn, profile_id=self.profile_id,
                                      question_id=goal.question_id, limit=10)
            state["evidence_count"] = sum(1 for r in rows if r.get("verdict") == "correct")
        return state

    # ---------------------------------------------------------------- 规划
    async def _plan(self, goal: Goal, state_digest: str, scratch: list[Step]) -> dict:
        """问模型下一步。返回 `{action, tool, args, reason, answer, question}`。"""
        messages = prompts.prompt_plan(
            goal_type=goal.type,
            goal_text=goal.text + (f"（达成标准：{goal.done_when}）"
                                   if goal.done_when else ""),
            state_digest=state_digest,
            scratch=[s.as_dict() for s in scratch],
            tools=tools.tools_for(self.mode),
        )
        raw = await self.llm.chat(messages, json_mode=True, max_tokens=400,
                                  temperature=0.2)
        return _parse_plan(raw)

    def _state_digest(self, goal: Goal) -> str:
        """给模型的"当前世界"（确定性，不调模型）。"""
        from . import analysis

        parts = [f"能力水平={analysis.ability_of(self.conn, self.profile_id)}"]
        if goal.question_id:
            q = ra.get_question(self.conn, goal.question_id)
            if q is not None:
                parts.append(f"这道题的知识点={q.get('kp') or []}")
                sub = ra.list_submissions(self.conn, profile_id=self.profile_id,
                                          question_id=goal.question_id, limit=1)
                if sub:
                    parts.append(f"上次判分={sub[0]['score']}/{sub[0]['max_score']}"
                                 f"（{sub[0]['verdict']}）")
                else:
                    parts.append("这道题还没作答过")
        if goal.kp:
            row = self.conn.execute(
                "SELECT p_mastery, level FROM weak_points WHERE profile_id=? AND kp=?",
                (self.profile_id, goal.kp)).fetchone()
            if row is not None:
                parts.append(f"{goal.kp} 掌握度={float(row['p_mastery']):.2f}"
                             f"（{row['level']}）")
        return "；".join(parts)

    def _fallback_answer(self, scratch: list[Step]) -> str:
        """模型没给答案时的兜底：把已经查到的信息诚实地摊开。"""
        done = [s for s in scratch if s.ok and s.result]
        if not done:
            return "这次没查到能帮上忙的东西。换个问法，或者告诉我你卡在哪一步？"
        return "我查到的信息：" + "；".join(s.result for s in done[-3:])


class _Rollback(Exception):
    """内部信号：让事务回滚。不向外抛。"""


# ===========================================================================
# 解析
# ===========================================================================

def _parse_plan(raw: str) -> dict:
    """解析模型的 JSON。解析失败就当成一次 `ask`（比猜一个工具安全）。"""
    text = str(raw or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return {"action": "ask", "question": "我没想清楚该怎么帮你，能换个说法吗？",
                "reason": "规划输出不是合法 JSON"}
    if not isinstance(data, dict):
        return {"action": "ask", "question": "我没想清楚该怎么帮你，能换个说法吗？"}
    action = str(data.get("action") or "").strip()
    if action not in ("tool", "done", "ask"):
        return {"action": "ask", "question": "我没想清楚该怎么帮你，能换个说法吗？"}
    return data


def _short(value: Any, limit: int = 80) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)[:limit]
