"""K3：把存量单元与旧 plan.json 迁到真实知识库 id（默认 dry-run）。

    python tools/migrate_legacy_kps.py            # 预演，不写任何文件
    python tools/migrate_legacy_kps.py --apply    # 备份后应用

映射源：kb_curation/unit_kp_map.json（git 中可审查、可复现）。
约束：
- 所有目标 id 必须已存在于 kp_nodes；不存在则整体失败，不写库；
- plan.json 里遇到没有 deck 默认规则的目录，整体失败；
- 已是 cn:/k12:/cur: 的 kp 原样保留；
- 重复运行结果一致。备份放在 reports/legacy_kp_backup/（gitignored）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import shutil
import sys
from collections import Counter

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

MAP_FILE = ROOT / "kb_curation" / "unit_kp_map.json"
DECK_ROOT = ROOT / "TeachingFlow" / "classroom" / "decks"
BACKUP_ROOT = ROOT / "reports" / "legacy_kp_backup"
REPORT = ROOT / "reports" / "legacy_kp_migration.md"
PREFIXES = ("cn:", "k12:", "cur:")


def say(text: str) -> None:
    print(text.encode("ascii", "replace").decode("ascii"))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="实际写库与改写 plan.json；默认只预演")
    ap.add_argument("--decks", default=str(DECK_ROOT))
    ap.add_argument("--db", default=None)
    a = ap.parse_args()

    doc = json.loads(MAP_FILE.read_text(encoding="utf-8"))
    unit_map: dict[str, list[str]] = doc["unit_map"]
    defaults: dict[str, str] = doc["deck_defaults"]
    rules: dict[str, list[dict]] = doc["rules"]

    from backend.modules.teaching_flow.classroom.store import db as dbm
    conn = dbm.connect(a.db)
    dbm.migrate(conn)

    # ---- 先验证全部目标 id，未通过就不写任何东西
    required = {kp for ids in unit_map.values() for kp in ids}
    required |= set(defaults.values())
    required |= {r["kp"] for rs in rules.values() for r in rs}
    marks = ",".join("?" * len(required))
    found = {r[0] for r in conn.execute(
        f"SELECT id FROM kp_nodes WHERE id IN ({marks})", sorted(required)
    )}
    missing = sorted(required - found)
    if missing:
        raise SystemExit("[FATAL] 映射里有不存在的 kp id：\n  " + "\n  ".join(missing))

    decks = pathlib.Path(a.decks)
    plan_paths = sorted(decks.glob("*/plan.json"))
    if not plan_paths:
        raise SystemExit(f"[FATAL] {decks} 下没有 plan.json")

    # ---- 先计算所有变更（内存中），避免改到一半失败
    plan_changes: list[tuple[pathlib.Path, dict, int, int]] = []
    for path in plan_paths:
        deck = path.parent.name
        if deck not in defaults:
            raise SystemExit(f"[FATAL] {deck} 没有 deck_defaults，拒绝猜测")
        plan = json.loads(path.read_text(encoding="utf-8"))
        before = after = 0
        for unit in plan.get("units") or []:
            mapped: list[str] = []
            for old in unit.get("kp") or []:
                old = str(old).strip()
                if not old:
                    continue
                before += 1
                if old.startswith(PREFIXES):
                    kp = old
                else:
                    kp = next(
                        (r["kp"] for r in rules.get(deck, []) if r["contains"] in old),
                        defaults[deck],
                    )
                    after += 1
                if kp not in mapped:
                    mapped.append(kp)
            unit["kp"] = mapped
        plan_changes.append((path, plan, before, after))

    # ---- 写库与文件
    if a.apply:
        BACKUP_ROOT.mkdir(parents=True, exist_ok=True)
        for path, _, _, _ in plan_changes:
            shutil.copy2(path, BACKUP_ROOT / f"{path.parent.name}.plan.json")

        with conn:
            for uid, ids in unit_map.items():
                exists = conn.execute("SELECT 1 FROM units WHERE id=?", (uid,)).fetchone()
                if not exists:
                    raise SystemExit(f"[FATAL] units 中不存在 id={uid}，未写库")
                conn.execute("UPDATE units SET kp_ids=? WHERE id=?",
                             (json.dumps(ids, ensure_ascii=False), uid))
        for path, plan, _, _ in plan_changes:
            path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8")

    # ---- 验证：库内映射和 plan 中所有 kp 都必须可解析
    unknown: list[str] = []
    for path, plan, _, _ in plan_changes:
        for unit in plan.get("units") or []:
            for kp in unit.get("kp") or []:
                if not kp.startswith(PREFIXES):
                    unknown.append(f"{path.parent.name}: {kp}")
    if unknown:
        raise SystemExit("[FATAL] 仍有未迁移 slug：\n" + "\n".join(unknown[:20]))

    unit_counts = Counter()
    for uid in unit_map:
        row = conn.execute("SELECT kp_ids FROM units WHERE id=?", (uid,)).fetchone()
        unit_counts["mapped" if row and row["kp_ids"] else "unmapped"] += 1

    report = [
        "# 存量知识库迁移报告",
        "",
        f"- 模式：**{'已应用' if a.apply else 'dry-run（未写入）'}**",
        f"- 单元映射：{len(unit_map)} 个",
        f"- plan.json：{len(plan_changes)} 份",
        f"- slug 替换：{sum(x[3] for x in plan_changes)} 处",
        f"- 目标 id 校验：{len(required)} 个全部存在",
        f"- 备份：`{BACKUP_ROOT}`（仅 apply 时生成）",
        "",
        "| 旧 plan | 原 kp 引用 | 替换 slug |",
        "|---|---|---|",
    ]
    for path, _, before, after in plan_changes:
        report.append(f"| {path.parent.name} | {before} | {after} |")
    report += [
        "",
        "## 边界",
        "",
        "- 《祝福》两个单元只映射到 `cn:cnc_h057`，因为当前语文库主要是课文级；",
        "  不把它包装成已有人物形象/环境描写的细粒度知识点。",
        "- 规则命不中时使用该 deck 的显式默认 kp，保证没有遗留 slug；",
        "  默认映射是兼容迁移，不代表每个旧 slug 都有独立的一一语义。",
        "",
    ]
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("\n".join(report), encoding="utf-8")
    say(f"[ok] mode={'apply' if a.apply else 'dry-run'} units={len(unit_map)} "
        f"plans={len(plan_changes)} slug_replaced={sum(x[3] for x in plan_changes)}")
    say(f"[ok] report -> {REPORT}")
    conn.close()


if __name__ == "__main__":
    main()
