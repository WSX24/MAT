"""底盘点查：把一个知识库文件看清楚，输出到 reports/base_inventory.md

用法：
    python tools/inspect_base.py data/k12kgraph/math.json --label "K12-KGraph / 数学"
    python tools/inspect_base.py data/cn-taxonomy/data/topics.json --label "cn-math-taxonomy"

设计原则：
* **不猜结构**。先打印顶层键和前几条记录，结构不认识就直说，不硬统计。
* 中文输出写文件，控制台只打 ASCII 摘要（避免 Windows 控制台乱码）。
* 只读，不改任何东西。
"""

from __future__ import annotations

import argparse
import collections
import json
import pathlib
import sys

REPORT = pathlib.Path("reports/base_inventory.md")


# ---------------------------------------------------------------- 读文件
def load(path: pathlib.Path):
    if not path.is_file():
        sys.exit(f"[x] 文件不存在: {path}")
    raw = json.loads(path.read_text(encoding="utf-8"))
    return raw


def unwrap(raw):
    """把各种可能的外壳剥开，返回 (nodes, edges, note)。"""
    if isinstance(raw, list):
        return raw, [], "顶层是 list"

    if isinstance(raw, dict):
        # 常见形态 1：{"nodes": [...], "edges": [...]}
        if "nodes" in raw or "edges" in raw:
            return raw.get("nodes") or [], raw.get("edges") or [], "nodes/edges 结构"

        # 常见形态 2：{"topics": [...], "dependencies": [...]}
        for nk in ("topics", "items", "data", "concepts"):
            if nk in raw:
                nodes = raw[nk]
                for ek in ("dependencies", "edges", "relations", "links"):
                    if ek in raw:
                        return nodes, raw[ek], f"{nk}/{ek} 结构"
                return nodes, [], f"{nk} 结构（无边）"

        return [], [], f"未识别的 dict，顶层键={list(raw)[:12]}"

    return [], [], f"未识别的类型: {type(raw).__name__}"


# ---------------------------------------------------------------- 统计
def node_kind(n: dict) -> str:
    for k in ("type", "label", "nodeType", "知识类型", "kind"):
        v = n.get(k)
        if v:
            return str(v)
    return "?"


def node_name(n: dict) -> str:
    for k in ("name", "名称", "title", "zh", "bookZh"):
        v = n.get(k)
        if v:
            return str(v)
    return ""


def node_subject(n: dict) -> str:
    for k in ("subject", "学科"):
        v = n.get(k)
        if v:
            return str(v)
    # 从 id 前缀猜：math_7a_rjb_cpt100
    nid = str(n.get("id", ""))
    if "_" in nid:
        return nid.split("_")[0]
    return "?"


def find_cycles(edges) -> list:
    """只查 prerequisites_for 的二元环（最快、最常见的一种）。"""
    pr = set()
    for e in edges:
        if not isinstance(e, dict):
            continue
        t = str(e.get("type") or e.get("kind") or "")
        if t in ("prerequisites_for", "prerequisite", "先修"):
            s = e.get("source") or e.get("src") or e.get("prerequisiteId")
            d = e.get("target") or e.get("dst") or e.get("topicId")
            if s and d:
                pr.add((str(s), str(d)))
    return sorted({tuple(sorted(p)) for p in pr if (p[1], p[0]) in pr and p[0] != p[1]})


def say(s: str) -> None:
    """控制台只打 ASCII，避免 Windows 控制台按 GBK 解码导致乱码。"""
    print(s.encode("ascii", "replace").decode("ascii"))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--label", default="")
    ap.add_argument("--keywords", default="导数,极限,切线,函数", help="逗号分隔")
    ap.add_argument("--report", default=str(REPORT))
    a = ap.parse_args()

    p = pathlib.Path(a.path)
    label = a.label or p.stem
    raw = load(p)
    nodes, edges, note = unwrap(raw)

    kinds = collections.Counter(node_kind(n) for n in nodes if isinstance(n, dict))
    subjects = collections.Counter(node_subject(n) for n in nodes if isinstance(n, dict))
    etypes = collections.Counter(
        str(e.get("type") or e.get("kind") or "?") for e in edges if isinstance(e, dict)
    )
    empties = [n for n in nodes if isinstance(n, dict) and not node_name(n).strip()]
    rings = find_cycles(edges)

    kws = [k for k in a.keywords.split(",") if k]
    hits = {}
    for k in kws:
        hits[k] = [node_name(n) for n in nodes
                   if isinstance(n, dict) and k in node_name(n)][:15]

    # ---- 控制台摘要（纯 ASCII，见报告看中文）
    say(f"[ok] {p}")
    say(f"     nodes={len(nodes)}  edges={len(edges)}  empty_name={len(empties)}  "
        f"mutual_prereq_pairs={len(rings)}")
    say(f"     node_kinds={dict(list(kinds.items())[:8])}")
    say(f"     subjects={dict(list(subjects.items())[:12])}")
    for i, k in enumerate(kws):
        say(f"     keyword#{i+1} hits = {len(hits[k])}")

    # ---- 写报告
    out = pathlib.Path(a.report)
    out.parent.mkdir(parents=True, exist_ok=True)
    new = not out.exists()
    lines = []
    if new:
        lines += ["# 底盘点查报告", "", "> 由 `tools/inspect_base.py` 生成。只读，可重复跑。", ""]

    lines += [
        f"## {label}",
        "",
        f"- 文件：`{p}`",
        f"- 结构：{note}",
        f"- 节点 {len(nodes)} / 边 {len(edges)}",
        f"- **空名节点 {len(empties)}**",
        f"- **二元前置环 {len(rings)}**",
        "",
        "### 节点类型",
        "",
    ]
    lines += [f"| {k} | {v} |" for k, v in kinds.most_common()] or ["| 无 | 0 |"]
    lines += ["", "### 学科分布", ""]
    lines += [f"| {k} | {v} |" for k, v in subjects.most_common()] or ["| 无 | 0 |"]
    lines += ["", "### 边类型", ""]
    lines += [f"| {k} | {v} |" for k, v in etypes.most_common()] or ["| 无 | 0 |"]

    lines += ["", "### 关键词命中", ""]
    for k in kws:
        lines += [f"**{k}**（{len(hits[k])} 条）：" + ("、".join(hits[k]) if hits[k] else "**无**"), ""]

    if rings:
        lines += ["", "### 前置环清单（需人工处理）", "", "```"]
        lines += [" <-> ".join(r) for r in rings[:30]]
        lines += ["```", ""]

    if empties:
        lines += ["", "### 空名节点 id（前 20）", "", "```"]
        lines += [str(n.get("id")) for n in empties[:20]]
        lines += ["```", ""]

    lines += ["", "---", ""]
    out.write_text(out.read_text(encoding="utf-8") + "\n".join(lines) if not new
                   else "\n".join(lines), encoding="utf-8")
    say(f"[ok] report -> {out}")


if __name__ == "__main__":
    main()
