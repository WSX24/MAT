"""知识库完整性体检（KB-08）。

用法：
    python tools/check_kp_integrity.py                 # 体检默认库
    python tools/check_kp_integrity.py --db path.sqlite
    CLASSROOM_DB=/tmp/x.sqlite python tools/check_kp_integrity.py

查六项（前三项是「能不能用」，后三项是「够不够用」）：

1. **环**   prerequisite / part_of 子图上的环。上游数据实测存在环（化学 3 处），
            必须自己检 —— 不能信 README 的「已验证 DAG」。
2. **空名** name 为空字符串的节点。实测存在被引用 16 次的空名节点，会让
            按名称检索的下游静默落空。
3. **孤儿** 一条边都不沾的节点（既不是别人的前置，也没有前置）。
4. **溯源覆盖率**  按学科族统计 source_ref / definition / importance_level 的填充率。
5. **强度填充率**  kp_edges.strength 的 hard|soft 覆盖率。没填 = 推荐顺序不可算。
6. **学科族分布**  每族节点数 + 每族的边数，用来对覆盖矩阵。

输出：控制台 ASCII 摘要 + reports/kp_integrity.md（中文，可重复跑覆盖写）。
只读库，不改任何数据。
"""

from __future__ import annotations

import argparse
import os
import pathlib
import sqlite3
import sys
from collections import defaultdict

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend" / "modules" / "teaching_flow" / "classroom"))

REPORT = pathlib.Path("reports/kp_integrity.md")

#: 参与环检测的边类型。related 允许成环（互为相关是正常的），只查这两类。
DAG_KINDS = ("prerequisite", "part_of")


def say(s: str) -> None:
    """控制台只打 ASCII，避免 Windows 控制台按 GBK 解码导致乱码。"""
    print(s.encode("ascii", "replace").decode("ascii"))


# ------------------------------------------------------------------ 连接
def connect(path: str | None) -> sqlite3.Connection:
    raw = path or os.environ.get("CLASSROOM_DB")
    if raw:
        p = pathlib.Path(raw)
    else:
        p = ROOT / "backend" / "storage" / "teaching_flow" / "state" / "classroom.sqlite"
    if not p.is_file():
        say(f"[x] db not found: {p}")
        say("    run the app once, or pass --db / set CLASSROOM_DB")
        sys.exit(2)
    conn = sqlite3.connect(str(p))
    conn.row_factory = sqlite3.Row
    return conn


def has_table(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def has_col(conn: sqlite3.Connection, table: str, col: str) -> bool:
    try:
        return col in {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
    except sqlite3.Error:
        return False


# ------------------------------------------------------------------ 检测
def find_cycles(neighbors: dict[str, list[str]], cap: int = 200) -> list[list[str]]:
    """DFS 找环（返回每条环的节点序列，末尾节点 = 起点）。

    知识库规模是几千节点，递归 DFS 足够；用迭代栈避免深度问题。
    """
    WHITE, GREY, BLACK = 0, 1, 2
    color: dict[str, int] = defaultdict(int)
    cycles: list[list[str]] = []

    for start in list(neighbors):
        if color[start] != WHITE:
            continue
        stack: list[tuple[str, int]] = [(start, 0)]
        path: list[str] = []
        while stack:
            node, idx = stack.pop()
            if idx == 0:
                if color[node] != WHITE:
                    continue
                color[node] = GREY
                path.append(node)
            kids = neighbors.get(node, [])
            if idx < len(kids):
                stack.append((node, idx + 1))
                nxt = kids[idx]
                if color[nxt] == GREY:
                    if nxt in path:
                        cycles.append(path[path.index(nxt):] + [nxt])
                        if len(cycles) >= cap:
                            return cycles
                elif color[nxt] == WHITE:
                    stack.append((nxt, 0))
            else:
                color[node] = BLACK
                if path and path[-1] == node:
                    path.pop()
    return cycles


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=None)
    ap.add_argument("--report", default=str(REPORT))
    a = ap.parse_args()

    conn = connect(a.db)

    if not has_table(conn, "kp_nodes"):
        say("[x] kp_nodes missing -- schema v5+ required")
        sys.exit(2)

    has_family = has_col(conn, "kp_nodes", "subject_family")
    has_def = has_col(conn, "kp_nodes", "definition")
    has_imp = has_col(conn, "kp_nodes", "importance_level")
    has_src = has_col(conn, "kp_nodes", "source_ref")
    e_has_strength = has_col(conn, "kp_edges", "strength")

    family_expr = "COALESCE(NULLIF(n.subject_family,''), '?' )" if has_family else "'?'"
    def_expr = "COALESCE(n.definition,'')" if has_def else "''"
    imp_expr = "n.importance_level" if has_imp else "NULL"
    src_expr = "COALESCE(n.source_ref,'')" if has_src else "''"

    # ---------- 节点总数 / 空名 / 孤儿
    total = conn.execute("SELECT COUNT(*) c FROM kp_nodes").fetchone()["c"]
    empty_name = conn.execute(
        "SELECT id FROM kp_nodes WHERE TRIM(COALESCE(name,''))='' ORDER BY id"
    ).fetchall()

    touched = {
        r["k"] for r in conn.execute(
            "SELECT src_kp AS k FROM kp_edges UNION SELECT dst_kp AS k FROM kp_edges"
        )
    }
    # 孤儿分两类，含义完全不同：
    #   · naked   —— 既没有边、也没有出处：**真垃圾**，该修该删；
    #   · isolated —— 有出处但没有前置关系：**上游特性**，不是缺陷。
    #     K12-KGraph 的 Concept 有 45% 只有 appears_in、没有 prerequisites_for，
    #     它们的教学顺序隐含在教材章节里，本来就不该编出前置边。
    naked, isolated = [], []
    for r in conn.execute("SELECT id, source_ref FROM kp_nodes"):
        if r["id"] in touched:
            continue
        (isolated if (r["source_ref"] or "").strip() else naked).append(r["id"])
    orphans = sorted(naked)          # 只有 naked 算「孤儿」
    isolated = sorted(isolated)

    # ---------- 环（按边类型分开算）
    rings: dict[str, list[list[str]]] = {}
    for kind in DAG_KINDS:
        nbr: dict[str, list[str]] = defaultdict(list)
        for r in conn.execute(
            "SELECT src_kp, dst_kp FROM kp_edges WHERE kind=?", (kind,)
        ):
            nbr[r["src_kp"]].append(r["dst_kp"])
        rings[kind] = find_cycles(nbr)

    # ---------- 覆盖率
    # 覆盖率必须按**来源**分开统计：三个来源的字段完整度不同（cn 有课标条目、
    # k12 只有教材章节、cur 是人补的骨架）。混成一把尺子，就会有人为了数字好看
    # 去删数据 —— 那是本末倒置。分开报，每个来源各自对自己的完整度负责。
    src_of = ("CASE WHEN n.id LIKE 'cn:%'  THEN 'cn'  "
              "     WHEN n.id LIKE 'k12:%' THEN 'k12' "
              "     WHEN n.id LIKE 'cur:%' THEN 'cur'  "
              "     ELSE 'other' END")
    rows = conn.execute(f"""
        SELECT {src_of} AS src,
               {family_expr} AS family,
               COUNT(*) AS nodes,
               ROUND(AVG({src_expr} <> ''), 3) AS src_cov,
               ROUND(AVG({def_expr} <> ''), 3) AS def_cov,
               ROUND(AVG({imp_expr} IS NOT NULL), 3) AS imp_cov
        FROM kp_nodes n
        GROUP BY src, family
        ORDER BY src, nodes DESC
    """).fetchall()
    cur_rows = []

    strength_rows = []
    if e_has_strength:
        strength_rows = conn.execute("""
            SELECT kind,
                   COUNT(*) AS edges,
                   ROUND(AVG(strength IN ('hard','soft')), 3) AS strength_cov
            FROM kp_edges GROUP BY kind ORDER BY edges DESC
        """).fetchall()
    else:
        strength_rows = conn.execute("""
            SELECT kind, COUNT(*) AS edges, NULL AS strength_cov
            FROM kp_edges GROUP BY kind ORDER BY edges DESC
        """).fetchall()

    # ---------- 控制台摘要
    say(f"[ok] db = {a.db or os.environ.get('CLASSROOM_DB') or '<default>'}")
    say(f"     nodes={total}  empty_name={len(empty_name)}  orphans={len(orphans)}  "
        f"no_prereq_but_sourced={len(isolated)}")
    for kind in DAG_KINDS:
        say(f"     cycles[{kind}] = {len(rings[kind])}")
    for r in rows:
        say(f"     family={r['family']!s:<12} nodes={r['nodes']:<6} "
            f"src={r['src_cov']!s:<6} def={r['def_cov']!s:<6} imp={r['imp_cov']}")
    for r in cur_rows:
        say(f"     curation[{r['family']}] nodes={r['nodes']} "
            f"src={r['src_cov']} def={r['def_cov']} imp={r['imp_cov']}")
    say(f"     edges={sum(r['edges'] for r in strength_rows)}")

    # ---------- 写报告
    L: list[str] = [
        "# 知识库完整性体检",
        "",
        "> 由 `tools/check_kp_integrity.py` 生成。只读，可重复跑（覆盖写）。",
        "",
        f"- 节点总数：**{total}**",
        f"- 空名节点：**{len(empty_name)}**",
        f"- 孤儿节点（无边且无出处，真垃圾）：**{len(orphans)}**",
        f"- 有出处但无前置关系（上游特性，非缺陷）：**{len(isolated)}**",
    ]
    for kind in DAG_KINDS:
        L.append(f"- `{kind}` 环：**{len(rings[kind])}**")
    L += ["", "## 覆盖率（按来源 × 学科族）", "",
          "> 三个来源的字段完整度本来就不同，混成一把尺子就会有人为了数字好看去删数据。",
          "> 分开报，各自对自己的完整度负责。",
          "",
          "| 来源 | 学科族 | 节点数 | 溯源覆盖率 | 定义覆盖率 | 课标层级覆盖率 |",
          "|---|---|---|---|---|---|"]
    label = {"cn": "cn（cn-taxonomy 主源）", "k12": "k12（K12-KGraph 补充）",
             "cur": "cur（人工补充）", "other": "other"}
    for r in rows:
        L.append(f"| {label.get(r['src'], r['src'])} | {r['family']} | {r['nodes']} | "
                 f"{r['src_cov']} | {r['def_cov']} | {r['imp_cov']} |")
    if not rows:
        L.append("| （无数据） | 0 | - | - | - | - |")

    L += ["", "## 边与强度填充", "", "| 边类型 | 条数 | strength 填充率 |", "|---|---|---|"]
    for r in strength_rows:
        L.append(f"| {r['kind']} | {r['edges']} | {r['strength_cov']} |")

    name_of = {r["id"]: (r["name"] or "(空)") for r in
               conn.execute("SELECT id, name FROM kp_nodes")}

    if any(rings.values()):
        L += ["", "## 环清单（必须处理）", ""]
        for kind in DAG_KINDS:
            if not rings[kind]:
                continue
            L += [f"### `{kind}`", "", "```"]
            for c in rings[kind][:50]:
                L.append(" -> ".join(f"{x}({name_of.get(x,'?')})" for x in c))
            L += ["```", ""]
    else:
        L += ["", "## 环清单", "", "无环 ✅", ""]

    if empty_name:
        L += ["## 空名节点", "", "```"]
        L += [r["id"] for r in empty_name[:50]]
        L += ["```", ""]
        if len(empty_name) > 50:
            L.append(f"（共 {len(empty_name)} 个，只列前 50）")
            L.append("")

    if isolated:
        L += ["## 有出处但无前置关系（前 20，不是缺陷）", "", "```"]
        L += isolated[:20]
        L += ["```", ""]

    if orphans:
        L += ["## 孤儿节点（无边且无出处，前 50）", "", "```"]
        L += orphans[:50]
        L += ["```", ""]

    L += ["## 判定", ""]
    bad = []
    if any(rings.values()):
        bad.append(f"环 {sum(len(v) for v in rings.values())} 个")
    if empty_name:
        bad.append(f"空名 {len(empty_name)} 个")
    if orphans:
        bad.append(f"孤儿 {len(orphans)} 个")
    L.append("- " + ("❌ 不可交付：" + "、".join(bad) if bad else "✅ 三项硬指标通过"))
    L.append("")

    out = pathlib.Path(a.report)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(L), encoding="utf-8")
    say(f"[ok] report -> {out}")
    conn.close()


if __name__ == "__main__":
    main()
