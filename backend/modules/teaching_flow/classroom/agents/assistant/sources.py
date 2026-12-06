"""题源：题目从哪来。

三个实现，**边界很清楚**：

| 实现 | 归属 | 状态 |
|---|---|---|
| `ImportedSource` | 助教侧 | ✅ 外部题库 / 手工 JSON 导入 |
| `DeckSource` | 助教侧 | ✅ 从 `plan.json` 规则式生成**占位题**（不是好题，只保证链路能跑） |
| `TeacherSource` | **教师侧** | ⏳ 只有协议，**不实现**（出题不归助教） |

`TeacherSource` 在这里只留协议，是为了让 `QuestionSource` 这个抽象是完整的：
将来教师侧实现它时，助教侧**一行都不用改**（接口设计 §1.4）。

⚠️ `DeckSource` 的题质量故意很低。它的用途是"没有教师 Agent 时，链路也能端到端跑通"，
不是"替代出题"。生成的题 `source='deck'`，教师上线后应该被替换掉。
"""

from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from backend.modules.teaching_flow.classroom.store import repo_assistant as ra

log = logging.getLogger("classroom.agents.sources")


@runtime_checkable
class QuestionSource(Protocol):
    """题源协议。三个实现共用它，助教只依赖这个协议。"""

    name: str

    async def generate(self, *, unit_id: str, kp: list[str], types: list[str],
                       count: int, difficulty: str = "medium",
                       seed: int | None = None) -> list[dict]:
        """返回待入库的题目（形状见接口设计 §2.2）。**不负责落库。**"""
        ...


# ===========================================================================
# ImportedSource：外部题库 / 手工 JSON
# ===========================================================================

class ImportedSource:
    """把外部 JSON 转成题目列表。

    典型用途：老师给了一份题库、或从别的系统导出来。
    与 `POST /questions/import` 走同一套字段校验（`_validate` 在路由里）。
    """

    name = "imported"

    def __init__(self, items: list[dict] | None = None, *, path: str | Path | None = None):
        self._items = list(items or [])
        self._path = Path(path) if path else None

    async def generate(self, *, unit_id: str = "", kp: list[str] | None = None,
                       types: list[str] | None = None, count: int = 0,
                       difficulty: str = "", seed: int | None = None) -> list[dict]:
        items = list(self._items)
        if self._path is not None:
            items.extend(_read_json_items(self._path))
        if types:
            items = [i for i in items if str(i.get("type") or "") in set(types)]
        if difficulty:
            items = [i for i in items if str(i.get("difficulty") or "") == difficulty]
        if kp:
            wanted = set(kp)
            items = [i for i in items if wanted & set(_as_list(i.get("kp")))]
        if count and count > 0:
            items = items[:count]
        for item in items:
            item.setdefault("source", "imported")
        return items


def _read_json_items(path: Path) -> list[dict]:
    if not path.is_file():
        log.warning("题库文件不存在：%s", path)
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        log.warning("题库文件读不出来：%s（%s）", path, e)
        return []
    if isinstance(data, dict):
        data = data.get("items") or []
    return [x for x in data if isinstance(x, dict)] if isinstance(data, list) else []


# ===========================================================================
# DeckSource：从 plan.json 规则式生成占位题
# ===========================================================================

class DeckSource:
    """从 `plan.json` 的语义 kp + summary 生成判断题。

    生成规则（确定性，无模型）：

    * 正题：`「{summary}」这个说法与本节课内容一致。` → 答案「对」
    * 反题：`本单元没有涉及「{summary}」。` → 答案「错」

    正反交替（按出现顺序的奇偶），保证同一套题里既有对也有错。

    **质量很低，这是有意的**：它只保证"没有教师 Agent 时链路能跑通"。
    `source='deck'` 标出来，将来可以整体筛掉重出。
    """

    name = "deck"

    def __init__(self, deck_root: Path | None = None):
        self.deck_root = deck_root

    async def generate(self, *, unit_id: str = "", kp: list[str] | None = None,
                       types: list[str] | None = None, count: int = 0,
                       difficulty: str = "easy", seed: int | None = None) -> list[dict]:
        if types and "judge" not in types:
            return []                      # 目前只会出判断题
        plan = self._load_plan(unit_id)
        if plan is None:
            return []

        rows = _semantic_units(plan)
        if kp:
            wanted = set(kp)
            rows = [r for r in rows if wanted & set(r["kp"])]
        if count and count > 0:
            rows = rows[:count]

        out: list[dict] = []
        for i, row in enumerate(rows):
            summary = row["summary"]
            if not summary:
                continue
            positive = (i % 2 == 0)
            stem = (f"「{summary}」这个说法与本节课内容一致。"
                    if positive else f"本单元没有涉及「{summary}」。")
            out.append({
                "type": "judge",
                "stem": stem,
                "answer_key": "对" if positive else "错",
                "intent": f"检查是否记得：{summary}",
                "kp": row["kp"],
                "difficulty": difficulty or "easy",
                "score": 2,
                "source": "deck",
            })
        return out

    def _load_plan(self, unit_id: str) -> dict | None:
        """读单元的 plan.json。测试可用 `deck_root` 注入目录。"""
        if self.deck_root is None:
            from backend.modules.teaching_flow.classroom.store import repo

            # 生产路径：由调用方传 unit 行进来会更准，但这里只有 unit_id，
            # 所以走一次查询。开销可接受（一次出题只调一次）。
            unit = self._unit_row(unit_id)
            if unit is None:
                return None
            from .kp_graph import _load_plan

            return _load_plan(unit, None)

        unit = self._unit_row(unit_id)
        if unit is None:
            return None
        from .kp_graph import _load_plan

        return _load_plan(unit, self.deck_root)

    def _unit_row(self, unit_id: str) -> dict | None:
        from backend.modules.teaching_flow.classroom.store import repo

        conn = getattr(self, "_conn", None)
        if conn is None:
            return None
        return repo.get_unit(conn, unit_id)

    def bind(self, conn: sqlite3.Connection) -> "DeckSource":
        """把连接挂上（生产用）。不 bind 就只能靠 `deck_root` 走测试路径。"""
        self._conn = conn
        return self


def _semantic_units(plan: dict) -> list[dict]:
    """从 plan.json 抽出「有语义 kp + 有 summary」的讲解单元。"""
    from .kp_graph import is_semantic

    out: list[dict] = []
    for unit in plan.get("units") or []:
        kps = [str(k) for k in (unit.get("kp") or []) if is_semantic(str(k))]
        summary = str(unit.get("summary") or "").strip()
        if not kps or not summary:
            continue
        out.append({"kp": kps, "summary": summary, "slide": unit.get("slide")})
    return out


# ===========================================================================
# TeacherSource：**只有协议，不实现**
# ===========================================================================

class TeacherSource:
    """教师 Agent 的出题能力（**不归助教负责，这里不实现**）。

    保留这个类是为了让 `QuestionSource` 抽象完整：
    教师侧实现 `generate()` 之后，助教侧只把 `POST /units/{id}/questions`
    的实现从 `503` 换成它，**其余一行都不用改**。

    出题契约（教师侧要满足的）见 `docs/教师Agent出题接口设计.md` §2。
    """

    name = "teacher"

    async def generate(self, *, unit_id: str, kp: list[str], types: list[str],
                       count: int, difficulty: str = "medium",
                       seed: int | None = None) -> list[dict]:
        raise NotImplementedError(
            "出题由教师 Agent 负责，助教侧不实现。"
            "契约见 docs/教师Agent出题接口设计.md §2。"
        )


# ===========================================================================
# 落库（题源 → 题库）
# ===========================================================================

def persist(conn: sqlite3.Connection, items: list[dict], *, unit_id: str = "",
            course_id: str = "", status: str = "available") -> dict:
    """把题源生成的题写进题库，并顺手补概念图节点。

    与 `POST /questions/import` 的区别：这里不做字段校验（信任题源），
    但**仍然补 kp 节点** —— 否则 `kp_exists` 会失败、错题本挂不上知识点。
    """
    from . import kp_graph

    ids: list[str] = []
    warnings: list[str] = []
    for item in items:
        data = dict(item)
        data.setdefault("status", status)
        qid = ra.insert_question(conn, data, unit_id=unit_id, course_id=course_id)
        ids.append(qid)
        kps = _as_list(data.get("kp"))
        for kp in kps:
            kp_graph.ensure_kp(conn, kp, course_id=course_id, unit_id=unit_id)
        if not kps:
            warnings.append(f"{qid} 没有 kp")
    return {"added": len(ids), "ids": ids, "warnings": warnings}


def _as_list(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(x) for x in raw if str(x).strip()]
    if isinstance(raw, str) and raw.strip():
        return [raw.strip()]
    return []
