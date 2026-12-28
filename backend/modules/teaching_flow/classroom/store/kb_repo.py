"""全局知识库只读访问层（K0）。

为什么需要它
------------
知识库节点是全局资产：`kp_nodes.course_id` / `unit_id` 均为空；课程单元通过
`units.kp_ids`（JSON 数组）引用它们。旧的 `kp_graph` 却按 kp_nodes 自己的
course_id/unit_id 过滤，所以直接把知识库灌进去后，课程图谱仍然是空的。

本模块只负责三件小事：
1. 读单元/课程关联的 kp id；
2. 按 id 取节点、边、题（kp 过滤在 SQL 与分页之前）；
3. 建课时把用户提出的学习需求解析成候选 kp，并附着到大纲单元上。

**不在本模块写知识库。** 新增/修正知识点走 `kb_curation/` + `build_kb.py`。
"""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any, Iterable

#: 知识库节点的合法前缀。业务自定义标签不属于全局知识库。
KP_PREFIXES = ("cn:", "k12:", "cur:")

#: 建课大纲里的学科写法 → cn-taxonomy 的 id 前缀。仅用于缩小搜索范围。
SUBJECT_PREFIX = {
    "数学": "cnm", "语文": "cnc", "英语": "cne",
    "物理": "cnp", "化学": "cnk", "生物": "cnb",
    "历史": "cnh", "地理": "cng", "道德与法治": "cnd", "思想政治": "cnz",
    "math": "cnm", "chinese": "cnc", "english": "cne",
    "physics": "cnp", "chemistry": "cnk", "biology": "cnb",
}

#: K12-KGraph 的 id 里使用学科全名，而不是 cn-taxonomy 的三字代码。
K12_SUBJECT = {"cnm": "math", "cnp": "physics", "cnk": "chemistry", "cnb": "biology"}

#: 太泛的名称不能用于自动绑定。「对应关系」命中「切线斜率与导数值的对应关系」
#: 就是典型误绑；这些词仍可在 /kb/search 里展示，但不自动选中。
GENERIC_KP_NAMES = {
    "概念", "定义", "性质", "意义", "关系", "对应关系", "应用", "运用", "方法",
    "原理", "特点", "特征", "分类", "过程", "结构", "作用", "变化", "实验",
    "计算", "判断", "认识", "了解", "掌握", "综合练习", "习题",
}


def _ids(value: Any) -> list[str]:
    """把 JSON 数组/逗号分隔值规整成去重后的 id 列表，保持原顺序。"""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = [x for x in value.split(",") if x.strip()]
    if not isinstance(value, (list, tuple)):
        return []
    out: list[str] = []
    for item in value:
        kp = str(item or "").strip()
        if kp and kp not in out:
            out.append(kp)
    return out


def kp_ids_for_unit(conn: sqlite3.Connection, unit_id: str) -> list[str]:
    row = conn.execute("SELECT kp_ids FROM units WHERE id=?", (unit_id,)).fetchone()
    return _ids(row["kp_ids"]) if row else []


def kp_ids_for_course(conn: sqlite3.Connection, course_id: str) -> list[str]:
    rows = conn.execute(
        "SELECT kp_ids FROM units WHERE course_id=? ORDER BY order_index, id",
        (course_id,),
    ).fetchall()
    out: list[str] = []
    for row in rows:
        for kp in _ids(row["kp_ids"]):
            if kp not in out:
                out.append(kp)
    return out


def nodes_by_ids(conn: sqlite3.Connection, kp_ids: Iterable[str]) -> list[dict]:
    ids = _ids(list(kp_ids))
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    rows = conn.execute(
        f"SELECT * FROM kp_nodes WHERE id IN ({marks}) "
        "ORDER BY CASE kind WHEN 'semantic' THEN 0 ELSE 1 END, order_index, id",
        ids,
    ).fetchall()
    return [dict(r) for r in rows]


def edges_for_kps(conn: sqlite3.Connection, kp_ids: Iterable[str]) -> list[dict]:
    """返回**两端都在给定集合内**的边，避免把无关全局图谱整片带出来。"""
    ids = _ids(list(kp_ids))
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    rows = conn.execute(
        f"SELECT * FROM kp_edges WHERE src_kp IN ({marks}) AND dst_kp IN ({marks}) "
        "ORDER BY kind, src_kp, dst_kp",
        ids + ids,
    ).fetchall()
    return [dict(r) for r in rows]


def questions_for_kps(conn: sqlite3.Connection, kp_ids: Iterable[str], *,
                      status: str = "available", quality: str = "ok",
                      limit: int = 50, offset: int = 0) -> list[dict]:
    """按 kp 集合查题。**先过滤，再分页**，解决旧实现先 LIMIT 后过滤的漏题。"""
    ids = _ids(list(kp_ids))
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    args: list[Any] = [*ids]
    sql = [
        "SELECT q.* FROM questions q WHERE EXISTS (",
        "  SELECT 1 FROM json_each(q.kp) AS je WHERE je.value IN (" + marks + ")",
        ")",
    ]
    if status:
        sql.append("AND q.status=?")
        args.append(status)
    if quality:
        sql.append("AND q.quality_flag=?")
        args.append(quality)
    else:
        sql.append("AND (q.quality_flag IS NULL OR q.quality_flag != 'suspect')")
    sql.append(
        "ORDER BY CASE q.difficulty WHEN 'easy' THEN 0 WHEN 'medium' THEN 1 "
        "WHEN 'hard' THEN 2 ELSE 3 END, q.id"
    )
    sql.append("LIMIT ? OFFSET ?")
    args.extend([max(1, min(int(limit), 200)), max(0, int(offset))])
    rows = conn.execute(" ".join(sql), args).fetchall()
    return [_decode_question(r) for r in rows]


def _decode_question(row: sqlite3.Row) -> dict:
    d = dict(row)
    for col in ("options", "kp", "rubric", "step_model", "gen_meta"):
        if col in d:
            try:
                d[col] = json.loads(d[col] or ("[]" if col != "gen_meta" else "{}"))
            except (TypeError, ValueError):
                pass
    return d


def validate_kp_ids(conn: sqlite3.Connection, kp_ids: Any) -> tuple[list[str], list[str]]:
    """返回 (合法 id, 数据库里不存在的 id)。只校验存在性，不做名称模糊猜测。"""
    ids = _ids(kp_ids)
    found = {r["id"] for r in nodes_by_ids(conn, ids)}
    return [x for x in ids if x in found], [x for x in ids if x not in found]


# ===========================================================================
# 学习需求 → 候选知识点
# ===========================================================================

def _norm(text: Any) -> str:
    return re.sub(r"[\s·・,，、;；:：\.。\-—_（）()\[\]【】/／]", "", str(text or "")).lower()


def _subject_prefix(subject: str) -> str:
    s = str(subject or "").strip().lower()
    return SUBJECT_PREFIX.get(s, SUBJECT_PREFIX.get(str(subject or "").strip(), ""))


def search_kps(conn: sqlite3.Connection, query: str, *, subject: str = "",
               limit: int = 12) -> list[dict]:
    """按名称/章节搜索候选 kp，返回带 score 的可解释结果。

    这里只提供候选，不把“搜到”当成“已选中”。自动附着另有更严格的阈值。
    """
    q = str(query or "").strip()
    nq = _norm(q)
    if len(nq) < 2:
        return []
    prefix = _subject_prefix(subject)
    args: list[Any] = []
    where = ""
    if prefix:
        # 只在本科目内搜。K12 目前没有语言/人文来源，因此只写 cn 条件即可。
        k12_name = K12_SUBJECT.get(prefix)
        if k12_name:
            where = "WHERE (id LIKE ? OR id LIKE ?)"
            args.extend([f"cn:{prefix}_%", f"k12:{k12_name}_%"])
        else:
            where = "WHERE id LIKE ?"
            args.append(f"cn:{prefix}_%")
    # 名称包含关系要在 Python 里算：单元标题往往比知识点名长，SQL 的
    # `name LIKE '%单元标题%'` 会直接漏掉「导数的几何意义：从割线到切线」。
    rows = conn.execute(
        "SELECT id, name, definition, source_ref, subject_family, node_type "
        f"FROM kp_nodes {where} ORDER BY id", args,
    ).fetchall()

    scored: list[tuple[float, dict]] = []
    for row in rows:
        name = row["name"] or ""
        nn = _norm(name)
        if not nn:
            continue
        if nn == nq:
            score, match = 100.0, "exact"
        elif len(nn) >= 3 and nn in nq:
            score, match = 80.0 + min(len(nn), 20) / 20, "name_in_query"
        elif len(nq) >= 3 and nq in nn:
            score, match = 55.0 + min(len(nq) / max(len(nn), 1), 1.0) * 10, "query_in_name"
        elif q and q in (row["source_ref"] or ""):
            score, match = 35.0, "in_source_ref"
        else:
            continue
        item = dict(row)
        item.update({"score": round(score, 2), "match": match})
        scored.append((score, item))
    scored.sort(key=lambda x: (-x[0], x[1]["id"]))
    return [x[1] for x in scored[:max(1, min(int(limit), 50))]]


def resolve_unit_kps(conn: sqlite3.Connection, unit: dict, *, subject: str = "",
                     max_kps: int = 5) -> list[str]:
    """给一个大纲单元选 kp。只接受足够明确的匹配，不拿模糊命中充数。

    规则：
    - 完整知识点名与库中名称一致，优先；
    - 库中知识点名（≥3 字）完整出现在单元标题/知识点描述里，可用；
    - 只有“某词是某名称的子串”这种弱匹配，不自动绑定。
    """
    if _ids(unit.get("kp_ids")):
        return _ids(unit["kp_ids"])
    texts = [str(x or "").strip() for x in (unit.get("knowledge_points") or [])]
    texts += [str(unit.get("title") or "").strip()]
    picked: list[str] = []
    for text in texts:
        nq = _norm(text)
        if len(nq) < 2:
            continue
        candidates = search_kps(conn, text, subject=subject, limit=8)
        if not candidates:
            continue
        for best in candidates:
            if best["match"] not in ("exact", "name_in_query") or best["score"] < 80:
                continue
            if _norm(best["name"]) in {_norm(x) for x in GENERIC_KP_NAMES}:
                continue
            if best["id"] not in picked:
                picked.append(best["id"])
            break
        if len(picked) >= max_kps:
            break
    return picked[:max_kps]


def attach_outline_kps(conn: sqlite3.Connection, outline: dict) -> dict:
    """给大纲的每个单元附着 kp_ids；有匹配时同步用库中名称替换知识清单。

    已有人工选择的 kp_ids 原样保留。匹配不到的单元保留原 knowledge_points，
    但 kp_ids 明确为空，交给后续人工选择或教师补充，不伪造绑定。
    """
    subject = str(outline.get("subject") or "")
    for chapter in outline.get("chapters") or []:
        for unit in chapter.get("units") or []:
            existing = _ids(unit.get("kp_ids"))
            if existing:
                continue
            ids = resolve_unit_kps(conn, unit, subject=subject)
            unit["kp_ids"] = ids
            if ids:
                # nodes_by_ids 为图谱展示排序；知识清单必须保留 resolve 的选择顺序。
                name_of = {r["id"]: r["name"] for r in nodes_by_ids(conn, ids)}
                names = [name_of[kp] for kp in ids if name_of.get(kp)]
                if names:
                    unit["knowledge_points"] = names
    return outline
