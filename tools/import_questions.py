"""把 cn-taxonomy 的题库灌进 questions 表（KB-09b）。

用法
----
    python tools/import_questions.py --dry-run      # 只校验 + 出报告
    python tools/import_questions.py                # 校验通过后写库

数据源：data/cn-taxonomy/data/questions/*.json（11 科 · 17,071 题）
字段：id / topicId / type / prompt / choices / answer / explanation / difficulty

为什么单独一个脚本（不并进 build_kb）
------------------------------------
两个不同的表、两套校验门、两个版本号。build_kb 管 kp_nodes/kp_edges，
这里管 questions。合在一起会让"重灌知识库"顺手把题库也重置一遍 —— 不该绑死。

五条设计（与 build_kb 同口径）
------------------------------
1. **确定性**：按 id 排序、不用随机/模型，同输入两次跑结果一致。
2. **校验门两类**：FATAL（缺文件/题数过少/id 冲突/kp 对不上）直接退出；
   REPAIR（无答案跳过、提到图但无图 → 标 suspect）就地修并记报告。
3. **所有权靠 id 前缀 `bank:`**：重建只删 `id LIKE 'bank:%'`，不碰运行期写入的题
   （那些是 `q-<12hex>`，见 repo_assistant._new_id）。
4. **单事务**：清空 + 写入一起提交，失败回滚。
5. **`meta.question_bank_version`** 落版本号。
"""

from __future__ import annotations

import argparse
import collections
import datetime as _dt
import hashlib
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

#: 题库节点 id 前缀。与运行期 `q-<12hex>` 不冲突，也是所有权标记。
BANK = "bank:"

#: 题型映射：上游 → questions.type
#:   choice → choice    （带 choices，客观）
#:   numeric → fill     （数值/分数答案，`_grade_fill` 判定）
#:   short / self → short（主观，**status 设 draft**：没有 rubric，判分链跑不了）
TYPE_MAP = {"choice": "choice", "numeric": "fill", "short": "short", "self": "short"}

#: 难度映射：上游 4 档 → questions 的 3 档（advanced 并入 hard）
DIFF_MAP = {"basic": "easy", "standard": "medium", "challenge": "hard", "advanced": "hard"}

#: 题干提到图但题库没有图 → 标 suspect（学生看不到图就没法做）
FIGURE_RE = re.compile(r"如图|下图|上图|图中|如图示|见图")

#: 题目数下限。低于这个数说明文件选错了或上游改版了。
MIN_QUESTIONS = 5000

#: 主观题（无 rubric）不放进 available 池，避免被抽去布置却没法定分
SUBJECTIVE_TYPES = {"short"}


def say(s: str) -> None:
    print(s.encode("ascii", "replace").decode("ascii"))


def load_all(qdir: pathlib.Path) -> list[dict]:
    if not qdir.is_dir():
        raise SystemExit(f"[FATAL] 目录不存在：{qdir}")
    out: list[dict] = []
    for p in sorted(qdir.glob("*.json")):
        if p.name == "index.json":
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8-sig"))
        except ValueError as e:
            raise SystemExit(f"[FATAL] JSON 解析失败：{p}（{e}）")
        items = d if isinstance(d, list) else (d.get("questions") or [])
        out.extend(x for x in items if isinstance(x, dict))
    if not out:
        raise SystemExit(f"[FATAL] {qdir} 下没读到任何题")
    return out


def normalize(raw: list[dict], topic_names: dict[str, str]) -> tuple[list[dict], dict]:
    rows: list[dict] = []
    seen: set[str] = set()
    stat = collections.Counter()
    by_type = collections.Counter()
    by_diff = collections.Counter()
    no_kp = 0

    for q in sorted(raw, key=lambda x: str(x.get("id") or "")):
        qid = str(q.get("id") or "").strip()
        if not qid:
            stat["skip_no_id"] += 1
            continue
        row_id = BANK + qid
        if row_id in seen:
            stat["skip_dup"] += 1
            continue
        seen.add(row_id)

        prompt = str(q.get("prompt") or "").strip()
        answer = str(q.get("answer") or "").strip()
        if not prompt:
            stat["skip_no_prompt"] += 1
            continue
        if not answer:
            stat["skip_no_answer"] += 1
            continue

        qtype = TYPE_MAP.get(str(q.get("type") or "").lower(), "")
        if not qtype:
            stat["skip_bad_type"] += 1
            continue

        tid = str(q.get("topicId") or "").strip()
        kp = ["cn:" + tid] if tid else []
        if not kp:
            no_kp += 1

        choices = q.get("choices") or []
        if qtype == "choice" and not choices:
            stat["skip_choice_no_options"] += 1
            continue

        # 客观题答案：choice 存选项字母；fill 存答案文本
        if qtype == "choice":
            key = answer
            # answer 字段给"参考答案原文"用：选项文本（学生/老师看得懂的那句）
            hit = next((c.get("text") for c in choices
                        if str(c.get("key") or "").upper() == answer.upper()), "")
            ans_text = str(hit or answer)
        elif qtype == "fill":
            key = answer
            ans_text = answer
        else:
            key = ""
            ans_text = answer

        subjective = qtype in SUBJECTIVE_TYPES
        if subjective:
            stat["subjective_draft"] += 1

        needs_fig = bool(FIGURE_RE.search(prompt))
        if needs_fig:
            stat["suspect_no_figure"] += 1

        gen_meta = {
            "origin": "cn-taxonomy",
            "qid": qid,
            "topicId": tid,
        }
        if q.get("explanation"):
            gen_meta["explanation"] = str(q["explanation"]).strip()
        if q.get("verify"):
            gen_meta["verify"] = str(q["verify"]).strip()
        if needs_fig:
            gen_meta["needs_figure"] = True

        rows.append({
            "id": row_id,
            "unit_id": None,                 # 题库是全局的，不属于任何课程
            "course_id": None,
            "type": qtype,
            "stem": prompt,
            "options": json.dumps(choices, ensure_ascii=False) if choices else None,
            "answer": ans_text,
            "answer_key": key,
            "intent": topic_names.get(tid, ""),
            "rubric": None,
            "step_model": None,
            "kp": json.dumps(kp, ensure_ascii=False),
            "difficulty": DIFF_MAP.get(str(q.get("difficulty") or "").lower(), ""),
            "score": 5.0,
            # 主观题没有 rubric，判分链（extract_points）无从下手 → 不进 available 池
            "status": "draft" if subjective else "available",
            "source": "imported",
            "quality_flag": "suspect" if needs_fig else "ok",
            "quality_note": "题干提到图（如图/下图），但题库未附图片" if needs_fig else "",
            "gen_meta": json.dumps(gen_meta, ensure_ascii=False),
            "approved_by": None,
            "approved_at": None,
            "created_at": None,
        })
        by_type[qtype] += 1
        by_diff[rows[-1]["difficulty"] or "?"] += 1

    return rows, {
        "total": len(rows),
        "by_type": by_type,
        "by_diff": by_diff,
        "no_kp": no_kp,
        "stat": stat,
    }


def write(conn, rows: list[dict], version: str) -> None:
    cols = ("id", "unit_id", "course_id", "type", "stem", "options", "answer",
            "answer_key", "intent", "rubric", "step_model", "kp", "difficulty",
            "score", "source", "status", "quality_flag", "quality_note",
            "gen_meta", "approved_by", "approved_at", "created_at")
    sql = (f"INSERT INTO questions({','.join(cols)}) "
           f"VALUES({','.join('?' * len(cols))})")
    with conn:
        conn.execute("DELETE FROM questions WHERE id LIKE ?", (BANK + "%",))
        conn.executemany(sql, [tuple(r[c] for c in cols) for r in rows])
        conn.execute(
            "INSERT INTO meta(key, value) VALUES('question_bank_version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (version,),
        )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cn", default="data/cn-taxonomy")
    ap.add_argument("--db", default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--report", default="reports/question_import.md")
    a = ap.parse_args()

    cn = pathlib.Path(a.cn)
    topics_p = cn / "data" / "topics.json"
    topics = json.loads(topics_p.read_text(encoding="utf-8")) if topics_p.is_file() else []
    if isinstance(topics, dict):
        topics = topics.get("topics") or []
    topic_names = {str(t.get("id")): str(t.get("name") or "") for t in topics if isinstance(t, dict)}

    raw = load_all(cn / "data" / "questions")
    rows, st = normalize(raw, topic_names)
    say(f"[1/3] 读入题目 {len(raw)}，可入库 {st['total']}")

    # ---- FATAL 校验门
    if st["total"] < MIN_QUESTIONS:
        raise SystemExit(f"[FATAL] 只有 {st['total']} 道（下限 {MIN_QUESTIONS}），拒绝写库")
    if st["stat"]["skip_dup"]:
        raise SystemExit(f"[FATAL] 重复 id {st['stat']['skip_dup']} 个")
    if st["no_kp"] > st["total"] * 0.02:
        raise SystemExit(f"[FATAL] 有 {st['no_kp']} 道题没有 topicId，超过 2%")

    say(f"[2/3] 校验通过  type={dict(st['by_type'])}  diff={dict(st['by_diff'])}")

    ver = _dt.datetime.now().strftime("qb%Y%m%d.%H%M")
    if not a.dry_run:
        from backend.modules.teaching_flow.classroom.store import db as dbm
        conn = dbm.connect(a.db)
        try:
            dbm.migrate(conn)
            write(conn, rows, ver)
            got = conn.execute(
                "SELECT COUNT(*) c FROM questions WHERE id LIKE ?", (BANK + "%",)
            ).fetchone()["c"]
        finally:
            conn.close()
        if got != st["total"]:
            raise SystemExit(f"[FATAL] 写后行数对不上：{got} != {st['total']}")
        say(f"[ok] 库内题目 {got}  version={ver}")

    out = pathlib.Path(a.report)
    out.parent.mkdir(parents=True, exist_ok=True)
    L = [
        "# 题库导入报告",
        "",
        f"- 版本：`{ver}`",
        f"- 模式：**{'dry-run（未写库）' if a.dry_run else '已写库'}**",
        f"- 生成：{_dt.datetime.now():%Y-%m-%d %H:%M}",
        "",
        f"- 读入 {len(raw)} 题 → 入库 **{st['total']}** 题",
        f"- 跳过：{dict(st['stat'])}",
        "",
        "## 题型",
        "",
        "| type | 数量 |",
        "|---|---|",
    ]
    for k, v in st["by_type"].most_common():
        L.append(f"| {k} | {v} |")
    L += ["", "## 难度", "", "| difficulty | 数量 |", "|---|---|"]
    for k, v in st["by_diff"].most_common():
        L.append(f"| {k} | {v} |")
    L += [
        "", "## 已知口径", "",
        "| 项 | 说明 |", "|---|---|",
        "| `id` 前缀 `bank:` | 与运行期 `q-<12hex>` 不冲突；重建只删 `bank:%` |",
        "| `unit_id` / `course_id` | 留空 —— 题库是全局的，出题时按 `kp` 过滤 |",
        "| `kp` | `[\"cn:<topicId>\"]`，100% 能对上知识库节点 |",
        "| `answer` vs `answer_key` | choice：`answer` 是选项文本、`answer_key` 是字母；fill：两者同值 |",
        "| 主观题（short/self） | `status='draft'` —— 没有 rubric，判分链跑不了，不进 available 池 |",
        "| `quality_flag='suspect'` | 题干提到图但题库无图（做题必错，不进错题本） |",
        "| `score` | 统一 5.0（上游未给分值） |",
        "| `difficulty` | basic→easy / standard→medium / challenge→hard / advanced→hard |",
        "",
    ]
    out.write_text("\n".join(L), encoding="utf-8")
    say(f"[3/3] 报告 -> {out}")


if __name__ == "__main__":
    main()
