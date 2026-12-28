"""概念图：把 `plan.json` 的扁平 `kp` 标签升级成「节点 + 前置边」。

为什么需要它
------------
题库/错题本/薄弱点/溯源四处都要「知识点」这个维度，但 `plan.json` 里的 `kp`
只是每个讲解单元上的**扁平字符串数组**：没有名字、没有层级、没有前置关系。
于是：

* 错题只能按字符串分组，学生看到的是 `P04-1pack用法讲解-2` 这种标签；
* 溯源（Q-04）无从下手 —— 不知道 `unit2-vocab` 的前置是 `unit2-words`。

本模块只做三件事：建图、补节点、走前置链。**全部确定性，零 LLM。**

两个必须知道的实测事实
----------------------
1. **`kp` 有两类，必须分开**（仓库 10 个真实 deck 实测：语义 298 / 页号派生 144，
   噪声 33%，其中一个 deck 100% 是页号派生）。
   页号派生的 kp 是 `script_gen._kp_for()` 的兜底产物，形如 `P04-xxx-2` ——
   它标记的是「第 4 页第 2 个讲解单元」，不是知识点。这类 kp 保留在
   `kp_nodes` 里（用于页面定位），但 `kind='page_derived'`，**不进统计**。
2. `kp` 本身是英文/拼音短标签（`pack-usage`），学生看不懂。
   `name` 先直接用 kp 字符串兜底；教师出题时会顺手用 `intent` 补中文名。
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from ._sql import transaction

#: 页号派生 kp 的前缀：`P01` / `P12` / `P04-xxx-2`
_PAGE_DERIVED = re.compile(r"^P\d\d")

KIND_SEMANTIC = "semantic"
KIND_PAGE_DERIVED = "page_derived"


def is_semantic(kp: str) -> bool:
    """这个 kp 是不是真知识点。

    `P01/P02…` 开头的是 `_kp_for()` 的兜底产物，不是知识点。
    题量公式、概念图、薄弱点三处都只认 semantic（见接口设计 §2.3 / §4.3）。
    """
    kp = (kp or "").strip()
    return bool(kp) and not _PAGE_DERIVED.match(kp)


def kp_kind(kp: str) -> str:
    return KIND_SEMANTIC if is_semantic(kp) else KIND_PAGE_DERIVED


# ===========================================================================
# 写：建图 / 补节点
# ===========================================================================

def ensure_kp(conn: sqlite3.Connection, kp: str, *, name: str = "",
              course_id: str = "", unit_id: str = "",
              difficulty: str = "", order_index: int = 0) -> bool:
    """确保节点存在（不存在就建，存在就补空字段）。返回是否新建。

    题目入库时顺手调用它，避免 `questions.kp` 指向一个不存在的节点
    —— 那样 `kp_exists` 校验会失败，错题本也挂不上知识点。
    """
    kp = (kp or "").strip()
    if not kp:
        return False
    row = conn.execute("SELECT id, name FROM kp_nodes WHERE id=?", (kp,)).fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO kp_nodes(id, course_id, unit_id, name, aliases, kind,"
            " difficulty, order_index) VALUES(?,?,?,?,?,?,?,?)",
            (kp, course_id, unit_id, name or kp, "[]", kp_kind(kp),
             difficulty, int(order_index)),
        )
        return True
    # 只补空字段，不覆盖已有值（中文名可能已被教师补过）
    if name and not (row["name"] or "").strip():
        conn.execute("UPDATE kp_nodes SET name=? WHERE id=?", (name, kp))
    return False


def rebuild(conn: sqlite3.Connection, *, course_id: str,
            units: list[dict] | None = None,
            deck_root: Path | None = None) -> dict:
    """从 `plan.json` 重建一个课程的概念图（幂等）。

    `units` 是 `repo.units_of_course()` 的行；不传就自己查。
    返回 `{nodes, edges, semantic, page_derived, units_read, warnings}`。

    四条边来源（接口设计 §2.3）：

    | 来源 | 边 |
    |---|---|
    | 同一单元内 kp 的出现顺序 | `prerequisite`（教学顺序） |
    | 同 `chapter` 的单元顺序 | `part_of` |
    | 其余 | 不建 |

    `plan.json` 的 `routes[].steps[].unit_id` 引的是**讲解单元**，不是 kp，
    所以建不出 kp 级的边 —— 宁可少建，不编假边。

    注意：**没有 `inferred` 列**。弱推断边用 `kind='related'` 表示，
    因为 sqlite 的复合主键已经是 `(src, dst, kind)`，再加一列要改主键。
    真正要区分强弱时看 `kind`：`prerequisite` = 强（来自教学顺序），
    `related` = 弱（来自路由/共现）。
    """
    if units is None:
        units = [dict(r) for r in conn.execute(
            "SELECT * FROM units WHERE course_id=? ORDER BY order_index", (course_id,))]

    warnings: list[str] = []
    nodes: dict[str, dict] = {}
    edges: set[tuple[str, str, str]] = set()
    units_read = 0

    for unit in units:
        plan = _load_plan(unit, deck_root)
        if plan is None:
            warnings.append(f"单元 {unit.get('id')} 没有 plan.json，跳过")
            continue
        units_read += 1

        # ---- 节点：按出现顺序，只收 semantic ----
        seq: list[str] = []
        for u in plan.get("units") or []:
            for kp in (u.get("kp") or []):
                kp = str(kp).strip()
                if not kp:
                    continue
                if kp not in nodes:
                    nodes[kp] = {
                        "id": kp,
                        "name": _guess_name(kp, u.get("summary")),
                        "unit_id": unit.get("id") or "",
                        "kind": kp_kind(kp),
                        "order_index": len(nodes),
                    }
                if is_semantic(kp) and kp not in seq:
                    seq.append(kp)

        # ---- 边：同单元内相邻 semantic kp → prerequisite ----
        for a, b in zip(seq, seq[1:]):
            if a != b:
                edges.add((a, b, "prerequisite"))

    # `plan.json` 的 routes 引的是 **unit_id（讲解单元）**，不是 kp，
    # 所以建不出 kp 级的 related 边 —— 宁可不建，也不要编一条假的。

    # ---- 边：同 chapter 的单元之间 part_of ----
    by_chapter: dict[str, list[str]] = {}
    for unit in units:
        chapter = (unit.get("chapter") or "").strip()
        unit_id = unit.get("id") or ""
        if chapter and unit_id:
            by_chapter.setdefault(chapter, []).append(unit_id)
    for chapter, uids in by_chapter.items():
        for prev, cur in zip(uids, uids[1:]):
            edges.add((prev, cur, "part_of"))

    # ---- 一个都没读到：**不动库** ----
    # 这是个真 bug 的教训：重建的语义是"以 plan.json 为准重写"，
    # 但一个 plan.json 都没读到的时候，"为准"的东西不存在 ——
    # 此时删库会把 ensure_kp 手工建的节点（导入题目时补的）全部抹掉。
    if units_read == 0:
        warnings.append("没有任何单元读到 plan.json，未改动概念图")
        return {"nodes": 0, "edges": 0, "semantic": 0, "page_derived": 0,
                "units_read": 0, "warnings": warnings, "skipped": True}

    # ---- 落库（幂等：先删本课程再写）----
    with transaction(conn):
        conn.execute(
            "DELETE FROM kp_edges WHERE src_kp IN "
            "(SELECT id FROM kp_nodes WHERE course_id=?) "
            "OR dst_kp IN (SELECT id FROM kp_nodes WHERE course_id=?)",
            (course_id, course_id),
        )
        conn.execute("DELETE FROM kp_nodes WHERE course_id=?", (course_id,))
        for node in nodes.values():
            conn.execute(
                "INSERT INTO kp_nodes(id, course_id, unit_id, name, aliases, kind,"
                " difficulty, order_index) VALUES(?,?,?,?,?,?,?,?)",
                (node["id"], course_id, node["unit_id"], node["name"], "[]",
                 node["kind"], "", node["order_index"]),
            )
        for src, dst, kind in sorted(edges):
            conn.execute(
                "INSERT OR IGNORE INTO kp_edges(src_kp, dst_kp, kind) VALUES(?,?,?)",
                (src, dst, kind),
            )

    semantic = sum(1 for n in nodes.values() if n["kind"] == KIND_SEMANTIC)
    return {
        "nodes": len(nodes),
        "edges": len(edges),
        "semantic": semantic,
        "page_derived": len(nodes) - semantic,
        "units_read": units_read,
        "warnings": warnings,
    }


def _guess_name(kp: str, summary: Any = "") -> str:
    """中文名兜底：先看 summary 能不能用，否则就用 kp 本身。

    `summary` 是讲解单元的一句话总结（如「pack 的动词用法」），
    对**单 kp 单元**它比 `kp` 可读得多。多 kp 单元不敢用（会把两个知识点混成一个名字）。
    """
    text = str(summary or "").strip()
    if text and len(text) <= 24 and is_semantic(kp):
        return text
    return kp


# ===========================================================================
# 读：前置链
# ===========================================================================

def prereq_chain(conn: sqlite3.Connection, kp: str, *, depth: int = 3) -> list[str]:
    """沿 `prerequisite` 边**反向**走，返回前置链（近的在前，不含自己）。

    防环：用 visited 集合。`depth` 限制广度，超了就截断 ——
    一个坏图不该让溯源卡死。
    """
    kp = (kp or "").strip()
    if not kp:
        return []
    out: list[str] = []
    seen = {kp}
    frontier = [kp]
    for _ in range(max(0, int(depth))):
        nxt: list[str] = []
        for cur in frontier:
            rows = conn.execute(
                "SELECT src_kp FROM kp_edges WHERE dst_kp=? AND kind='prerequisite'",
                (cur,),
            ).fetchall()
            for row in rows:
                src = row["src_kp"]
                if src and src not in seen:
                    seen.add(src)
                    out.append(src)
                    nxt.append(src)
        if not nxt:
            break
        frontier = nxt
    return out


def nodes_of_course(conn: sqlite3.Connection, course_id: str) -> list[dict]:
    """课程的概念图节点。

    优先通过 `units.kp_ids` 读**全局知识库**；只有没有映射的旧课程才回退到
    `kp_nodes.course_id`（运行期由 ensure_kp 写入的课程标签）。
    两种数据不能混用，否则同一课程会出现两套 id。
    """
    from backend.modules.teaching_flow.classroom.store import kb_repo

    ids = kb_repo.kp_ids_for_course(conn, course_id)
    if ids:
        return kb_repo.nodes_by_ids(conn, ids)
    rows = conn.execute(
        "SELECT * FROM kp_nodes WHERE course_id=? "
        "ORDER BY CASE kind WHEN 'semantic' THEN 0 ELSE 1 END, order_index",
        (course_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def nodes_of_unit(conn: sqlite3.Connection, unit_id: str) -> list[dict]:
    """单元的概念图节点：优先全局 `units.kp_ids`，无映射才走旧 unit_id。"""
    from backend.modules.teaching_flow.classroom.store import kb_repo

    ids = kb_repo.kp_ids_for_unit(conn, unit_id)
    if ids:
        return kb_repo.nodes_by_ids(conn, ids)
    rows = conn.execute(
        "SELECT * FROM kp_nodes WHERE unit_id=? "
        "ORDER BY CASE kind WHEN 'semantic' THEN 0 ELSE 1 END, order_index",
        (unit_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def edges_of_course(conn: sqlite3.Connection, course_id: str) -> list[dict]:
    from backend.modules.teaching_flow.classroom.store import kb_repo

    ids = kb_repo.kp_ids_for_course(conn, course_id)
    if ids:
        return kb_repo.edges_for_kps(conn, ids)
    rows = conn.execute(
        "SELECT e.* FROM kp_edges e JOIN kp_nodes n ON n.id=e.src_kp "
        "WHERE n.course_id=? ORDER BY e.kind, e.src_kp, e.dst_kp",
        (course_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def semantic_kps(conn: sqlite3.Connection, unit_id: str) -> list[str]:
    """某单元的语义 kp 列表（题量公式用；页号派生的不返回）。"""
    rows = nodes_of_unit(conn, unit_id)
    return [r["id"] for r in rows if (r.get("kind") or KIND_SEMANTIC) == KIND_SEMANTIC]


# ===========================================================================
# 内部
# ===========================================================================

def _load_plan(unit: dict, deck_root: Path | None) -> dict | None:
    """读单元的 plan.json。找不到就返回 None（调用方记 warning，不抛）。

    `deck_root` 只给测试用：生产走 `deck.store` 的固定目录。
    """
    pptx = str(unit.get("pptx_path") or "")
    if not pptx:
        return None
    try:
        from backend.modules.teaching_flow.classroom.deck.store import deck_dir, make_deck_id, plan_json

        deck_id = make_deck_id(pptx)
        path = (Path(deck_root) / deck_id / "plan.json") if deck_root else plan_json(deck_id)
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


