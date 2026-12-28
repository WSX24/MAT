"""覆盖矩阵：把底座的「学科 × 学段」数出来（KB-01 交付物）。

用法：
    python tools/coverage_matrix.py --cn data/cn-taxonomy/data/topics.json
    python tools/coverage_matrix.py --cn ... --k12kg data/k12kgraph/math.json

为什么要单独一个脚本：
    各底座的字段口径不同（cn-taxonomy 用 id 前缀分学科、grade 是 1–16，
    其中 13–16 是选择性必修册次而不是真实年级；K12-KGraph 用 `book` 如 7a/8b）。
    这个脚本把两者归一成「学科 × 小学/初中/高中」，好让覆盖矩阵能横向对比。

输出：控制台 ASCII 摘要 + reports/coverage_matrix.md（中文）
只读，不改任何东西。
"""

from __future__ import annotations

import argparse
import collections
import json
import pathlib
import sys

REPORT = pathlib.Path("reports/coverage_matrix.md")

#: cn-taxonomy 的 id 前缀 → 学科名
CN_PREFIX = {
    "cnm": "数学", "cnc": "语文", "cne": "英语", "cnd": "道德与法治",
    "cnh": "历史", "cng": "地理", "cnb": "生物", "cnp": "物理",
    "cnk": "化学", "cnz": "思想政治", "cns": "小学科学",
}

#: 展示顺序（与真实课标一致：小学没有物理化学生物，化学从初三起）
ORDER = ["数学", "语文", "英语", "道德与法治", "历史", "地理", "生物",
         "物理", "化学", "思想政治", "小学科学"]

STAGES = ["小学1-6", "初中7-9", "高中10-16"]


def say(s: str) -> None:
    print(s.encode("ascii", "replace").decode("ascii"))


def stage_of_grade(g: int) -> str:
    """1–6 小学 / 7–9 初中 / 10 以上高中。

    注意：cn-taxonomy 用 13–16 表示选择性必修的册次（不是高四到高七），
    所以 10–16 一律归高中。
    """
    if 1 <= g <= 6:
        return "小学1-6"
    if 7 <= g <= 9:
        return "初中7-9"
    return "高中10-16"


def stage_of_book(book: str) -> str | None:
    """K12-KGraph 的 book 形如 1a / 7b / bx1 / xzxbx2。"""
    b = (book or "").strip().lower()
    if not b:
        return None
    if b[0].isdigit():
        n = int(b[0])
        return "小学1-6" if n <= 6 else ("初中7-9" if n <= 9 else "高中10-16")
    return "高中10-16"          # bx / xzxbx 都是高中


def load_cn(path: pathlib.Path):
    items = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(items, dict):
        items = items.get("topics") or []
    m = collections.defaultdict(collections.Counter)
    for t in items:
        if not isinstance(t, dict):
            continue
        pre = str(t.get("id", "")).split("_")[0]
        subject = CN_PREFIX.get(pre, pre)
        g = t.get("grade")
        if isinstance(g, int):
            m[subject][stage_of_grade(g)] += 1
        else:
            m[subject]["未标"] += 1
    return m


def load_k12(path: pathlib.Path, subject: str):
    d = json.loads(path.read_text(encoding="utf-8"))
    nodes = d.get("nodes") or []
    m = collections.defaultdict(collections.Counter)
    for n in nodes:
        if not isinstance(n, dict):
            continue
        if str(n.get("label") or n.get("type") or "") not in (
            "Concept", "Skill", "Experiment"
        ):
            continue
        # 册次不在 properties 里，在 id 里：math_7a_rjb_cpt12 / math_xzxbx2_rjb_skl3
        parts = str(n.get("id", "")).split("_")
        book = parts[1] if len(parts) > 2 else ""
        st = stage_of_book(book)
        if st:
            m[subject][st] += 1
        else:
            m[subject]["未标"] += 1
    return m


def render(title: str, m: dict, note: str) -> list[str]:
    L = [f"## {title}", "", note, "",
         "| 学科 | 合计 | " + " | ".join(STAGES) + " |",
         "|---|---|" + "---|" * len(STAGES)]
    for s in ORDER + [k for k in m if k not in ORDER]:
        if s not in m:
            continue
        r = m[s]
        cells = [str(r.get(c, 0)) if r.get(c, 0) else "·" for c in STAGES]
        L.append(f"| {s} | {sum(r.values())} | " + " | ".join(cells) + " |")
    tot = collections.Counter()
    for s in m:
        for c, v in m[s].items():
            tot[c] += v
    L.append("| **合计** | **" + str(sum(tot.values())) + "** | "
             + " | ".join(f"**{tot.get(c,0)}**" if tot.get(c, 0) else "·"
                          for c in STAGES) + " |")
    L.append("")
    return L


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cn", default="data/cn-taxonomy/data/topics.json")
    ap.add_argument("--k12kg", default=None)
    ap.add_argument("--k12kg-subject", default="数学")
    ap.add_argument("--report", default=str(REPORT))
    a = ap.parse_args()

    blocks: list[str] = ["# 覆盖矩阵（学科 × 学段）", "",
                         "> 由 `tools/coverage_matrix.py` 生成。只读，可重复跑。", ""]

    cn_path = pathlib.Path(a.cn)
    if cn_path.is_file():
        m = load_cn(cn_path)
        blocks += render("cn-math-taxonomy（11 科）", m,
                         "口径：`grade` 1–6 小学 / 7–9 初中 / 10–16 高中"
                         "（13–16 是选择性必修册次，不是真实年级）。")
        for s in ORDER:
            if s in m:
                r = m[s]
                say(f"     cn  {s:<12} {sum(r.values()):>5}  "
                    + " ".join(f"{c}={r.get(c,0):<5}" for c in STAGES))
        say(f"[ok] cn-taxonomy: {sum(sum(r.values()) for r in m.values())} topics")

    k12_path = pathlib.Path(a.k12kg) if a.k12kg else None
    if k12_path and k12_path.is_file():
        m2 = load_k12(k12_path, a.k12kg_subject)
        blocks += render(f"K12-KGraph（{a.k12kg_subject}）", m2,
                         "口径：取 `Concept`/`Skill`/`Experiment` 节点，"
                         "按 id 里的册次（如 `math_7a_...` / `math_xzxbx2_...`）归学段；"
                         "`Exercise`/`Section`/`Chapter`/`Book` 不计入知识点数。")
        for s, r in m2.items():
            say(f"     k12 {s:<12} {sum(r.values()):>5}  "
                + " ".join(f"{c}={r.get(c,0):<5}" for c in STAGES))

    out = pathlib.Path(a.report)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(blocks), encoding="utf-8")
    say(f"[ok] report -> {out}")


if __name__ == "__main__":
    main()
