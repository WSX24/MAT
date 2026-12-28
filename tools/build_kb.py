"""构建知识库：把 data/ 下的第三方知识图谱灌进 kp_nodes / kp_edges（KB-06）。

用法
----
    python tools/build_kb.py --dry-run        # 只校验 + 出报告，一行不写库
    python tools/build_kb.py                  # 校验通过后写库
    python tools/build_kb.py --db path.sqlite --cn data/cn-taxonomy

设计要点（每一条都在解决一个真实故障）
------------------------------------
1. **确定性**：同一个输入跑两次结果必须逐字节相同 —— 否则所有指标都失去意义。
   所以：固定遍历顺序、不用随机、不用模型、时间戳只写进报告不写进数据。
2. **校验门分两类**：
   * FATAL（缺文件 / 解析失败 / 节点数过少 / id 冲突）→ 直接退出，一行不写；
   * REPAIR（空名 / 环 / 端点缺失）→ 就地修掉并记进报告。
   区分这两类很关键：上游数据本来就带 6 个空名节点和 3 个环（K12-KGraph 实测），
   如果把"可修复问题"也当成 FATAL，就永远灌不进去了。
3. **所有权靠 id 前缀**：知识库节点一律 `cn:` 开头。重建时只删 `id LIKE 'cn:%'`，
   不碰 `kp_graph.ensure_kp()` 在运行期写入的课程标签（那些是 `pack-usage` / `P04-xxx-2`）。
   —— 这样"知识库可全量重建"和"课程进度不可丢"两件事就不冲突了。
4. **单事务**：清空 + 写入一个事务，中途失败自动回滚到上一版，不会留半新半旧的库。
5. **`meta.kb_version`**：写进库，三个人能确认用的是同一版数据。
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import pathlib
import re
import sqlite3
import sys
from collections import Counter, defaultdict

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

#: 知识库节点 id 前缀。既是命名空间（避免与上游 id 撞），也是所有权标记。
OWN = "cn:"

#: 学科前缀 → (学科名, 学科族)。cns=小学科学。
SUBJECTS = {
    "cnm": ("数学", "science"),
    "cnp": ("物理", "science"),
    "cnk": ("化学", "science"),
    "cnb": ("生物", "science"),
    "cns": ("小学科学", "science"),
    "cnc": ("语文", "language"),
    "cne": ("英语", "language"),
    "cnh": ("历史", "humanities"),
    "cng": ("地理", "humanities"),
    "cnd": ("道德与法治", "humanities"),
    "cnz": ("思想政治", "humanities"),
}

#: 上游 `type` → kp_nodes.node_type（四值）。
#: conceptual 是"概念"，其余四种（procedural/application/modeling/reasoning）都是"能力"。
NODE_TYPES = {
    "conceptual": "concept",
    "procedural": "skill",
    "application": "skill",
    "modeling": "skill",
    "reasoning": "skill",
}

#: 节点数下限。低于这个数说明文件选错了或上游改版了 —— 宁可不写库。
MIN_NODES = 500

#: 册次归一化：(学科前缀, 上游写法) → 标准册次。
#:
#: 每条都能用**章号交叉验证**，不是猜：
#:   · 数学「高一」的内部章号只有 一–五 → 人教A版必修第一册正是 1–5 章；
#:   · 数学「高二」的内部章号只有 六–十 → 必修第二册正是 6–10 章
#:     （这些内容实际在高一学年学，标「高二」是错的）；
#:   · 「九年级上册/下册」与「九上/九下」是同一本书的两种写法（前者仅 2 条，
#:     且都是「综合与实践」跨章内容），初中段统一用短名。
#: 归一化后数学册数从 25 → 23，与 12 小学 + 6 初中 + 2 必修 + 3 选必 吻合。
BOOK_FIX = {
    ("cnm", "高一"): "必修第一册",
    ("cnm", "高二"): "必修第二册",
    ("cnm", "九年级上册"): "九上",
    ("cnm", "九年级下册"): "九下",
}


def fix_book(prefix: str, book: str) -> str:
    """按 BOOK_FIX 归一化册次名；没有规则的返回原样。"""
    return BOOK_FIX.get((prefix, book), book)

#: 课堂提问：题干含这些词 = 依赖外部候选项或图片，口头问不成立。
#: 实测（v2026.11.27）：「4 和 2 比哪个大」自带候选，可直接问；
#: 而「下面哪一个是长方体？」要图、「哪一句说的是线段？」要选项 —— 那些不算。
NEEDS_OPTIONS = re.compile(
    r"下列|下面哪|哪一句|哪一幅|哪一张|图中|如图|下图|上图|哪一个图|哪个图"
)

#: 答案超过这个字数就不适合课堂口头问（学生一句说不完，老师也没法确认）。
MAX_ANSWER_CHARS = 30

#: 课标条目里能对应「掌握/理解/了解」三级的动词。
#: 用课标**自己的**词汇，不是我发明的分级 —— 这是这一层可审计的前提。
LEVEL_VERBS = (("掌握", "掌握"), ("运用", "掌握"),
               ("理解", "理解"),
               ("了解", "了解"), ("知道", "了解"), ("认识", "了解"))

STAGES = ((1, 6, "小学1-6"), (7, 9, "初中7-9"), (10, 16, "高中10-16"))


def say(s: str) -> None:
    """控制台只打 ASCII，避免 Windows 控制台按 GBK 解码乱码。"""
    print(s.encode("ascii", "replace").decode("ascii"))


def sha256(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def stage_of(grade) -> str:
    try:
        g = int(grade)
    except (TypeError, ValueError):
        return "未标"
    for lo, hi, name in STAGES:
        if lo <= g <= hi:
            return name
    return "未标"


# ===========================================================================
# 课标依据：把 topics[].standards 解析成「可翻页核查」的出处
# ===========================================================================

def load_standards(cn_dir: pathlib.Path) -> dict:
    """课标条目表：id → {text, page_or_ref, verbatim}。文件不在就返回空表。"""
    p = cn_dir / "data" / "cn-curriculum-standards.json"
    if not p.is_file():
        return {}
    doc = load_json(p)
    return {it["id"]: it for it in (doc.get("items") or []) if isinstance(it, dict) and it.get("id")}


def standard_ref(ids: list[str], items: dict) -> str | None:
    """把课标条目 ID 拼成 `课标 cms-2022:X（印刷页 18）`。

    为什么只拼出处、**不推三级**：
      实测一条课标条目最多被 105 个知识点引用（只有 254 条是 1:1），
      且被引条目中只有 37.4% 含单一等级动词。条目级的行为动词下放到
      知识点级就没有依据了 —— 那时应该老实留空，而不是编一个。
    """
    if not ids:
        return None
    pages: list[str] = []
    for i in ids:
        pg = _page_of(str((items.get(i) or {}).get("page_or_ref") or ""))
        if pg and pg not in pages:
            pages.append(pg)
    head = "、".join(ids)
    tail = f"（{'、'.join(pages)}）" if pages else ""
    return f"课标 {head}{tail}"


#: `page_or_ref` 有四种写法（"印刷页15" / "课标印刷页码 18" / "人教社转载 PDF 印刷页15，…" / 纯描述），
#: 统一抽成 `印刷页N`。抽不出就留空 —— 报告里会统计抽不出的条数，不猜。
_PAGE_PAT = re.compile(r"印刷页(?:码)?\s*(\d+)")


def _page_of(raw: str) -> str:
    m = _PAGE_PAT.search(raw or "")
    return f"印刷页{m.group(1)}" if m else ""


# ===========================================================================
# 读
# ===========================================================================

def load_json(path: pathlib.Path):
    if not path.is_file():
        raise SystemExit(f"[FATAL] 文件不存在：{path}")
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as e:
        raise SystemExit(f"[FATAL] JSON 解析失败：{path}（{e}）")


def unwrap_list(raw, key: str) -> list:
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict):
        return raw.get(key) or []
    return []


# ===========================================================================
# 第二个来源：K12-KGraph（理科 4 科的补充源）
#
# 为什么需要它：单个底座粒度不均 —— cn-taxonomy 的物理是「一小节 1 个知识点」
# （八上一册 29 个），而 K12-KGraph 同一册有 160 个（长度、长度单位、参照物、
# 运动与静止的相对性…）。实测物理同名重叠只有 89 条，合并后 262 → 约 1,520。
#
# 分工：
#   · cn-taxonomy 是**主源** —— 带课标条目，负责"这条要求出自课标第几条"；
#   · K12-KGraph 是**补充源** —— 带教材章节路径，负责粒度。
#   重叠时保留 cn 那条（它有课标依据），K12 那条跳过并计数。
#
# 前缀 `k12:`，与 `cn:` / `cur:` 三个命名空间互不覆盖。
# ===========================================================================

K12_PREFIX = "k12:"
K12_SUBJECT_NAMES = {"math": "数学", "physics": "物理", "chemistry": "化学", "biology": "生物"}


def _norm_name(s: str) -> str:
    """名字归一化：去括号补充、去标点空格，用于跨源去重。"""
    s = re.sub(r"[（(][^）)]*[）)]", "", s or "")
    return re.sub(r"[\s·・,，、;；:：\.。\-—/／]", "", s).lower()


def load_k12kg(dir_path: pathlib.Path, known_norm: set[str]) -> tuple[list[dict], list[dict], dict]:
    """读 K12-KGraph 的分科文件，返回 (节点行, 边行, 统计)。

    `known_norm` 是已存在名字的归一化集合（来自 cn:），同名的不再重复建节点。
    """
    files = sorted(dir_path.glob("*.json")) if dir_path and dir_path.is_dir() else []
    nodes: list[dict] = []
    edges: list[dict] = []
    stat = {"files": [], "nodes": 0, "edges": 0, "dup_name": 0, "no_loc": 0, "bad_endpoint": 0}
    k12_ids: set[str] = set()

    for f in files:
        subject = f.stem
        if subject not in K12_SUBJECT_NAMES:
            continue
        try:
            doc = json.loads(f.read_text(encoding="utf-8-sig"))
        except ValueError as e:
            say(f"  [warn] {f.name} 解析失败（{e}）")
            continue
        stat["files"].append(f.name)
        by_id = {n["id"]: n for n in doc.get("nodes") or [] if isinstance(n, dict) and n.get("id")}

        # 位置链：Concept --appears_in--> Section --is_part_of--> Chapter --is_part_of--> Book
        up: dict[str, str] = {}
        appear: dict[str, str] = {}
        for e in doc.get("edges") or []:
            if not isinstance(e, dict):
                continue
            if e.get("type") == "is_part_of":
                up[e["source"]] = e["target"]
            elif e.get("type") == "appears_in":
                appear[e["source"]] = e["target"]

        def loc(nid: str) -> str:
            sec = appear.get(nid)
            parts = []
            cur, hops = sec, 0
            while cur and hops < 4:
                nm = (by_id.get(cur) or {}).get("name")
                if nm:
                    parts.append(nm)
                cur = up.get(cur)
                hops += 1
            return " ".join(reversed(parts))

        for n in doc.get("nodes") or []:
            if not isinstance(n, dict) or n.get("label") not in ("Concept", "Skill"):
                continue
            name = (n.get("name") or "").strip()
            if not name:
                continue
            nn = _norm_name(name)
            if nn in known_norm:
                stat["dup_name"] += 1
                continue
            known_norm.add(nn)
            nid = K12_PREFIX + n["id"]
            k12_ids.add(nid)
            props = n.get("properties") or {}
            place = loc(n["id"])
            if not place:
                stat["no_loc"] += 1
            nodes.append({
                "id": nid,
                "course_id": None, "unit_id": None,
                "name": name,
                "aliases": json.dumps([], ensure_ascii=False),
                "kind": "semantic",
                "difficulty": None,
                "order_index": len(nodes),
                "definition": str(props.get("definition") or "").strip() or None,
                # importance 不入库：上游写的是「掌握/重要/了解」，其中「重要」不是课标词汇，
                # 混进 importance_level 会让"课标三级"失去意义。宁可空着。
                "importance_level": None,
                "subject_family": "science",
                "node_type": "concept" if n.get("label") == "Concept" else "skill",
                "source_ref": f"教材：{place}" if place else None,
                "mastery_criteria": None,
            })

        for e in doc.get("edges") or []:
            if not isinstance(e, dict) or e.get("type") != "prerequisites_for":
                continue
            s = K12_PREFIX + str(e.get("source") or "")
            d = K12_PREFIX + str(e.get("target") or "")
            if s not in k12_ids or d not in k12_ids or s == d:
                stat["bad_endpoint"] += 1
                continue
            edges.append((s, d, "hard",
                          str((e.get("properties") or {}).get("relations") or "").strip()[:200] or None))

    uniq: dict[tuple[str, str], tuple] = {}
    for row in sorted(edges):
        uniq.setdefault((row[0], row[1]), row)
    broken: list[str] = []
    kept, broken = break_cycles(list(uniq.values()))
    stat["nodes"] = len(nodes)
    stat["edges"] = len(kept)
    stat["broken"] = broken
    return nodes, kept, stat


# ===========================================================================
# 人工补充源 kb_curation/*.json
#
# 为什么要有它：build_kb 每次**全量重写** `cn:` 前缀的行。手工补的知识点如果没有
# 单独的家，下一次重建就被冲掉了。所以人工内容放独立目录、独立前缀 `cur:`，
# 由构建脚本合并进来 —— 既能重建，又能 git diff，还能审计是谁补的。
#
# 格式（每个 .json 一个学科/一本册）：
#   {
#     "source": "人教版《道德与法治》九年级下册（教材目录）",
#     "subject_family": "humanities",
#     "node_type": "concept",
#     "nodes": [{"id": "df9b_u1", "name": "我们共同的世界",
#                "definition": "…", "source_ref": "教材：九下 第一单元",
#                "importance_level": "了解", "mastery_criteria": ["…"]}],
#     "edges": [{"src": "df9b_u1", "dst": "cn:cnd_xxx",
#                "kind": "prerequisite", "strength": "hard"}]
#   }
# ===========================================================================

CUR_PREFIX = "cur:"


def load_curation(dir_path: pathlib.Path, known_ids: set[str]) -> tuple[list[dict], list[dict], dict]:
    """读 kb_curation/*.json，返回 (节点行, 边行, 统计)。

    id 一律加 `cur:` 前缀，避免与 `cn:` 撞。边两端必须能在「cn: ∪ cur:」里找到，
    找不到就丢弃并计数 —— 一条指向不存在节点的边会让溯源静默断掉。
    """
    files = sorted((dir_path or pathlib.Path("kb_curation")).glob("*.json"))
    nodes: list[dict] = []
    raw_edges: list[dict] = []
    stat = {"files": [], "nodes": 0, "edges": 0, "bad_endpoint": 0, "dup": 0}
    seen = set(known_ids)

    for f in files:
        try:
            doc = json.loads(f.read_text(encoding="utf-8-sig"))
        except ValueError as e:
            say(f"  [warn] {f.name} 解析失败，跳过（{e}）")
            continue
        stat["files"].append(f.name)
        family = str(doc.get("subject_family") or "humanities")
        ntype = str(doc.get("node_type") or "concept")
        for i, n in enumerate(doc.get("nodes") or []):
            if not isinstance(n, dict):
                continue
            name = str(n.get("name") or "").strip()
            if not name:
                continue
            nid = CUR_PREFIX + str(n.get("id") or f"{f.stem}_{i}").strip()
            if nid in seen:
                stat["dup"] += 1
                continue
            seen.add(nid)
            crit = n.get("mastery_criteria") or []
            nodes.append({
                "id": nid,
                "course_id": None, "unit_id": None,
                "name": name,
                "aliases": json.dumps(n.get("aliases") or [], ensure_ascii=False),
                "kind": "semantic",
                "difficulty": n.get("difficulty"),
                "order_index": int(n.get("order_index") or 9000) + i,
                "definition": str(n.get("definition") or "").strip() or None,
                "subject_family": family,
                "node_type": ntype,
                "importance_level": n.get("importance_level"),
                "source_ref": str(n.get("source_ref") or "").strip() or None,
                "mastery_criteria": json.dumps(crit, ensure_ascii=False) if crit else None,
            })
        for e in doc.get("edges") or []:
            if isinstance(e, dict):
                raw_edges.append(e)

    edges: list[dict] = []
    for e in raw_edges:
        src = str(e.get("src") or "").strip()
        dst = str(e.get("dst") or "").strip()
        src = src if src.startswith((OWN, CUR_PREFIX)) else CUR_PREFIX + src
        dst = dst if dst.startswith((OWN, CUR_PREFIX)) else CUR_PREFIX + dst
        if src not in seen or dst not in seen or src == dst:
            stat["bad_endpoint"] += 1
            continue
        st = str(e.get("strength") or "soft").strip().lower()
        edges.append({
            "src_kp": src, "dst_kp": dst,
            "kind": str(e.get("kind") or "prerequisite"),
            "strength": st if st in ("hard", "soft") else "soft",
            "source_ref": str(e.get("source_ref") or "").strip() or None,
        })

    stat["nodes"] = len(nodes)
    stat["edges"] = len(edges)
    return nodes, edges, stat


# ===========================================================================
# 规范化：节点
# ===========================================================================

def normalize_nodes(topics: list[dict], std_items: dict | None = None) -> tuple[list[dict], dict]:
    """topics.json → 待写入的 kp_nodes 行 + 统计。"""
    std_items = std_items or {}
    rows: list[dict] = []
    skipped_empty = []
    skipped_bad_id = []
    seen = set()
    dup = []
    by_family = Counter()
    by_stage = Counter()
    by_subject = Counter()
    type_map = Counter()
    no_desc = 0
    no_criteria = 0
    std_hit = 0
    std_refs = 0
    std_page = 0
    book_fixed = 0
    cq_usable = 0
    cq_unusable = 0
    cq_needs_opt = 0

    for t in topics:
        if not isinstance(t, dict):
            continue
        raw_id = str(t.get("id") or "").strip()
        name = str(t.get("name") or "").strip()

        if not raw_id:
            skipped_bad_id.append("(无 id)")
            continue
        kp_id = OWN + raw_id
        if kp_id in seen:
            dup.append(kp_id)
            continue

        prefix = raw_id.split("_")[0]
        subject, family = SUBJECTS.get(prefix, (prefix, "science"))
        chapter_raw = str(t.get("chapter") or "").strip()

        # REPAIR：空名节点无法被任何按名检索的下游使用（K12-KGraph 实测有 6 个
        # 被引用 16 次的空名节点）。用 chapter 兜底，兜不住才跳过。
        if not name:
            if chapter_raw:
                name = chapter_raw[:60]
            else:
                skipped_empty.append(kp_id)
                continue

        desc = str(t.get("description") or "").strip()
        if not desc:
            no_desc += 1
        criteria = t.get("mastery_criteria") or []
        if not criteria:
            no_criteria += 1

        # 课堂提问：一问一答 + 两个标记。
        # usable=False 的仍然入库（当参考素材看），只是课堂侧不该拿去口头问。
        cq = t.get("diagnostic_question")
        check_question = None
        if isinstance(cq, dict) and str(cq.get("question") or "").strip():
            qtxt = str(cq["question"]).strip()
            atxt = str(cq.get("answer") or "").strip()
            needs_options = bool(NEEDS_OPTIONS.search(qtxt))
            usable = bool(atxt) and len(atxt) <= MAX_ANSWER_CHARS and not needs_options
            check_question = json.dumps(
                {"q": qtxt, "a": atxt, "usable": usable, "needs_options": needs_options},
                ensure_ascii=False,
            )
            if usable:
                cq_usable += 1
            else:
                cq_unusable += 1
            if needs_options:
                cq_needs_opt += 1

        order = 0
        try:
            order = int(t.get("grade") or 0) * 1000 + len(rows) % 1000
        except (TypeError, ValueError):
            order = len(rows)

        rows.append({
            "id": kp_id,
            "course_id": None,           # 知识库节点不属于任何一门课
            "unit_id": None,             # 教材「章」的原文放 source_ref，unit 由课程侧绑
            "name": name,
            "aliases": json.dumps([], ensure_ascii=False),
            "kind": "semantic",          # 只有 semantic 进 BKT（kp_graph.is_semantic）
            "difficulty": None,
            "order_index": order,
            "definition": desc,
            "subject_family": family,
            "node_type": NODE_TYPES.get(str(t.get("type") or ""), "skill"),
            "importance_level": None,    # v1 不映射（课标条目级动词不能下放到知识点级，见 standard_ref）
            "source_ref": None,          # 下面拼：教材章节 + 课标条目 + 课标印刷页
            "mastery_criteria": json.dumps(criteria, ensure_ascii=False) if criteria else None,
            "check_question": check_question,
        })

        # source_ref = 「教材：<章>；<课标 cms-xxx（印刷页 N）>」
        # 设计文档里 source_ref 的定位就是「教材册次+页码 / 课标条目号」，两者都塞这里。
        # 册次先归一（BOOK_FIX）：只换开头那一段，后面的「第X章 章名 小节号」原样保留。
        chapter = chapter_raw
        if chapter:
            head, _, tail = chapter.partition(" ")
            fixed = fix_book(prefix, head)
            if fixed != head:
                chapter = f"{fixed} {tail}".strip()
                book_fixed += 1
        ids = [str(s.get("id")) for s in (t.get("standards") or [])
               if isinstance(s, dict) and s.get("id")]
        sref = standard_ref(ids, std_items)
        parts = []
        if chapter:
            parts.append(f"教材：{chapter}")
        if sref:
            parts.append(sref)
        rows[-1]["source_ref"] = "｜".join(parts) or None
        if sref:
            std_hit += 1
            std_refs += len(ids)
            if "印刷页" in sref:
                std_page += 1
        seen.add(kp_id)
        by_family[family] += 1
        by_stage[stage_of(t.get("grade"))] += 1
        by_subject[subject] += 1
        type_map[str(t.get("type") or "?")] += 1

    return rows, {
        "total": len(rows),
        "skipped_empty": skipped_empty,
        "skipped_bad_id": skipped_bad_id,
        "dup": dup,
        "by_family": by_family,
        "by_stage": by_stage,
        "by_subject": by_subject,
        "type_map": type_map,
        "no_desc": no_desc,
        "no_criteria": no_criteria,
        "std_hit": std_hit,
        "std_refs": std_refs,
        "std_page": std_page,
        "book_fixed": book_fixed,
        "cq_usable": cq_usable,
        "cq_unusable": cq_unusable,
        "cq_needs_opt": cq_needs_opt,
    }


# ===========================================================================
# 规范化：边
# ===========================================================================

def normalize_edges(deps: list[dict], node_ids: set[str]) -> tuple[list[dict], dict]:
    """dependencies.json → 待写入的 kp_edges 行 + 统计。

    方向约定必须与 `kp_graph.prereq_chain` 一致：
        src_kp = 前置（先学），dst_kp = 后置（后学）
        prereq_chain 走的就是 `WHERE dst_kp=? AND kind='prerequisite'`。
    """
    raw_pairs = []
    missing_endpoint = 0
    bad = 0
    strength = Counter()

    for d in deps:
        if not isinstance(d, dict):
            continue
        pre = str(d.get("prerequisiteId") or "").strip()
        post = str(d.get("topicId") or "").strip()
        if not pre or not post:
            bad += 1
            continue
        src, dst = OWN + pre, OWN + post
        if src not in node_ids or dst not in node_ids:
            missing_endpoint += 1
            continue
        if src == dst:
            bad += 1
            continue
        s = str(d.get("strength") or "").strip().lower()
        if s not in ("hard", "soft"):
            s = "soft"
        strength[s] += 1
        raw_pairs.append((src, dst, s, str(d.get("reason") or "").strip()[:200] or None))

    # 去重 + 固定顺序（确定性）
    uniq: dict[tuple[str, str], tuple[str, str, str, str | None]] = {}
    for src, dst, s, why in sorted(raw_pairs):
        uniq.setdefault((src, dst), (src, dst, s, why))

    rows, broken = break_cycles(list(uniq.values()))
    return rows, {
        "total": len(rows),
        "deduped": len(raw_pairs) - len(uniq),
        "broken": broken,
        "missing_endpoint": missing_endpoint,
        "bad": bad,
        "strength": strength,
    }


def break_cycles(edges: list[tuple]) -> tuple[list[dict], list[str]]:
    """断环：DFS 找出"回边"并删掉，返回 (保留的边, 被删的回边)。

    为什么必须自己断：上游声称 DAG，实测 K12-KGraph 化学子图有 3 个环
    （GitHub issue #8/#11）。`prereq_chain` 虽然用 visited 防死循环，
    但环会让"根因"判到错的节点上 —— 脏边比没边更糟。

    确定性：邻接表按 (src, dst) 排序后遍历，所以同一个图每次断掉的边都一样。
    """
    adj: dict[str, list[str]] = defaultdict(list)
    for src, dst, *_ in sorted(edges):
        adj[src].append(dst)
    for k in adj:
        adj[k].sort()

    WHITE, GREY, BLACK = 0, 1, 2
    color: dict[str, int] = defaultdict(int)
    removed: set[tuple[str, str]] = set()

    for start in sorted(adj):
        if color[start] != WHITE:
            continue
        stack: list[tuple[str, int]] = [(start, 0)]
        while stack:
            node, idx = stack.pop()
            if idx == 0:
                if color[node] != WHITE:
                    continue
                color[node] = GREY
            kids = adj.get(node, [])
            if idx < len(kids):
                stack.append((node, idx + 1))
                child = kids[idx]
                if color[child] == GREY:
                    # 回边：会在环上，删掉它
                    removed.add((node, child))
                elif color[child] == WHITE:
                    stack.append((child, 0))
            else:
                color[node] = BLACK

    kept = [e for e in edges if (e[0], e[1]) not in removed]
    broken = [f"{s} -> {d}" for s, d in sorted(removed)]
    return [
        {"src_kp": s, "dst_kp": d, "kind": "prerequisite",
         "strength": st, "source_ref": why}
        for s, d, st, why in kept
    ], broken


# ===========================================================================
# 写库
# ===========================================================================

def connect(db_path: str | None) -> sqlite3.Connection:
    from backend.modules.teaching_flow.classroom.store import db as dbm
    conn = dbm.connect(db_path)
    dbm.migrate(conn)
    return conn


def write(conn: sqlite3.Connection, nodes: list[dict], edges: list[dict], version: str) -> None:
    """单事务：只清自己那一份（id LIKE 'cn:%'），写入，落版本号。"""
    cols = ("id", "course_id", "unit_id", "name", "aliases", "kind", "difficulty",
            "order_index", "definition", "subject_family", "node_type",
            "importance_level", "source_ref", "mastery_criteria", "check_question")
    sql_n = (f"INSERT INTO kp_nodes({','.join(cols)}) "
             f"VALUES({','.join('?' * len(cols))})")
    sql_e = ("INSERT OR REPLACE INTO kp_edges(src_kp, dst_kp, kind, strength, source_ref) "
             "VALUES(?,?,?,?,?)")

    with conn:                                   # 事务：异常自动回滚
        # 两个来源一起清：cn:（底座）+ cur:（人工补充）。业务表不受影响。
        # 三个来源一起清：cn:（主源）+ k12:（补充源）+ cur:（人工）。业务表不受影响。
        pref = (OWN + "%", K12_PREFIX + "%", CUR_PREFIX + "%")
        conn.execute(
            "DELETE FROM kp_edges WHERE src_kp LIKE ? OR dst_kp LIKE ? "
            "OR src_kp LIKE ? OR dst_kp LIKE ? OR src_kp LIKE ? OR dst_kp LIKE ?",
            pref + pref,
        )
        conn.execute(
            "DELETE FROM kp_nodes WHERE id LIKE ? OR id LIKE ? OR id LIKE ?", pref)
        # r.get 而不是 r[c]：三个来源的节点字典键不完全一样（k12/cur 没有 check_question），
        # 缺的列写 NULL 就行 —— 加一列不该逼着所有来源同时改。
        conn.executemany(sql_n, [tuple(r.get(c) for c in cols) for r in nodes])
        conn.executemany(sql_e, [(e["src_kp"], e["dst_kp"], e["kind"],
                                  e["strength"], e["source_ref"]) for e in edges])
        conn.execute(
            "INSERT INTO meta(key, value) VALUES('kb_version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (version,),
        )


# ===========================================================================
# 报告
# ===========================================================================

def build_report(st: dict, ver: str, outs: dict, dry: bool) -> str:
    n, e = st["nodes"], st["edges"]
    L = [
        "# 知识库构建报告",
        "",
        f"- 版本：`{ver}`",
        f"- 模式：**{'dry-run（未写库）' if dry else '已写库'}**",
        f"- 生成：{_dt.datetime.now():%Y-%m-%d %H:%M}",
        "",
        "> 判定：**确定性**（同输入两次跑结果一致）、**可重建**（只动 `cn:` 前缀的行）、",
        "> **单事务**（失败回滚到上一版）。",
        "",
        "## 输入",
        "",
        "| 文件 | 大小 | sha256（前16位） |",
        "|---|---|---|",
    ]
    for name, p in outs.items():
        if isinstance(p, pathlib.Path) and p.is_file():
            L.append(f"| `{p}` | {p.stat().st_size/1024/1024:.1f} MB | `{sha256(p)[:16]}` |")

    L += ["", "## 节点", "",
          f"- 入库：**{n['total']}**",
          f"- 空名跳过：{len(n['skipped_empty'])}",
          f"- id 重复：{len(n['dup'])}",
          f"- 无 description：{n['no_desc']}",
          f"- 无 mastery_criteria：{n['no_criteria']}",
          "", "### 按学科族", "", "| 学科族 | 节点数 |", "|---|---|"]
    for k, v in n["by_family"].most_common():
        L.append(f"| {k} | {v} |")
    L += ["", "### 按学段", "", "| 学段 | 节点数 |", "|---|---|"]
    for k, v in n["by_stage"].most_common():
        L.append(f"| {k} | {v} |")
    L += ["", "### 按学科", "", "| 学科 | 节点数 |", "|---|---|"]
    for k, v in n["by_subject"].most_common():
        L.append(f"| {k} | {v} |")

    k12 = st.get("k12") or {}
    if k12.get("files"):
        L += ["", "## 补充源（K12-KGraph）", "",
              f"- 文件：{'、'.join(k12['files'])}",
              f"- 新增节点 {k12['nodes']} / 边 {k12['edges']}"
              f"（同名跳过 {k12['dup_name']}，无位置 {k12['no_loc']}，"
              f"断环 {len(k12.get('broken') or [])}）",
              "- `source_ref` = `教材：<册> <章> <节>`（K12-KGraph 的 appears_in/is_part_of 链还原）",
              "- **`importance_level` 故意留空**：上游写「掌握/重要/了解」，"
              "其中「重要」不是课标词汇，混进来会让三级失去意义",
              ""]

    cur = st.get("curation") or {}
    if cur.get("files"):
        L += ["", "## 人工补充源（kb_curation）", "",
              f"- 文件：{'、'.join(cur['files'])}",
              f"- 节点 {cur['nodes']} / 边 {cur['edges']}"
              f"（端点缺失丢弃 {cur['bad_endpoint']}，重复 id 跳过 {cur['dup']}）",
              "- 前缀 `cur:`，与底座 `cn:` 一起入库、一起重建；文件本身在 git 里，可 diff、可审计。",
              ""]

    L += ["", "## 课堂提问（check_question）", "",
          "> 只作**课堂口头提问的参考素材**：不进 `questions` 表，不进作业选题池，不参与判分。",
          "",
          f"- 可直接口头问（`usable=true`）：**{n.get('cq_usable', 0)}**",
          f"- 不可口头问（`usable=false`）：{n.get('cq_unusable', 0)}",
          f"  - 其中依赖外部候选项/图（`needs_options=true`）：{n.get('cq_needs_opt', 0)}",
          "",
          "判定规则（写死在 `build_kb.py` 的 `NEEDS_OPTIONS` / `MAX_ANSWER_CHARS`）：",
          "",
          "| 条件 | 结果 | 理由 |",
          "|---|---|---|",
          "| 题干含「下列/下面哪/哪一句/图中/如图…」 | `needs_options=true` → 不可口头问 | 要选项或图片才成立 |",
          "| 答案 > 30 字 | `usable=false` | 学生一句说不完 |",
          "| 其余 | `usable=true` | 「4 和 2 比哪个大」这类自带候选，可直接问 |",
          "",
          "## 课标依据", "",
          f"- 有课标条目引用的知识点：**{n['std_hit']}** / {n['total']}"
          f"（{n['std_hit']/max(n['total'],1):.1%}）",
          f"- 引用条数合计：{n['std_refs']}",
          f"- 其中能定位到**课标印刷页码**的：{n['std_page']}"
          f"（{n['std_page']/max(n['total'],1):.1%}）",
          "- `source_ref` 形如：`教材：选必二 第五章 5.1｜课标 cms-2022:H.MM.03（课标印刷页码 45）`",
          "",
          "### 为什么 `importance_level` 仍然为空", "",
          "实测三条，任何一条都足以否掉「按课标条目下放三级」：",
          "",
          "| 事实 | 数字 |",
          "|---|---|",
          "| 一条课标条目最多被几个知识点引用 | **105**（只有 254 条是 1:1） |",
          "| 被引用条目中只含单一等级动词的比例 | **37.4%** |",
          "| `verbatim=true`（逐字原文）的条目 | **0 条**（全部是转述，80 条标「待核」） |",
          "| 有课标印刷页码的条目 | **1039/1039 = 100%** |",
          "",
          "> 所以 v1 的选择是：**给可核查的出处（课标条目号 + 印刷页码），不编造三级标签**。",
          "> 想要逐点三级，只能人工标目标章节 —— 那是 v2 的事。",
          "",
          "## 边", "",
          f"- 入库：**{e['total']}**",
          f"- 去重：{e['deduped']}",
          f"- **断环删边：{len(e['broken'])}**",
          f"- 端点缺失丢弃：{e['missing_endpoint']}",
          f"- 格式错误丢弃：{e['bad']}",
          "", "| strength | 条数 |", "|---|---|"]
    for k, v in e["strength"].most_common():
        L.append(f"| {k} | {v} |")

    if e["broken"]:
        L += ["", "### 被删掉的环（回边，需人工复核）", "", "```"]
        L += e["broken"][:30]
        L += ["```", ""]
    if n["skipped_empty"]:
        L += ["", "### 空名节点（已跳过）", "", "```"]
        L += n["skipped_empty"][:30]
        L += ["```", ""]
    if n["dup"]:
        L += ["", "### 重复 id（已跳过后续出现）", "", "```"]
        L += n["dup"][:30]
        L += ["```", ""]

    L += [
        "", "## 已知口径（写报告时要一起说）", "",
        "| 字段 | 装的是什么 | 强度 |",
        "|---|---|---|",
        "| `definition` | 上游 `description`，即**学习目标描述**（\"能认读并写出 1 到 5\"），"
        "**不是教材定义原文** | 中 |",
        "| `importance_level` | v1 **全部为空** —— 课标三级只对目标章节人工标 | — |",
        "| `source_ref` | 上游 `chapter`（如\"选必二 第五章 5.1\"），**无页码** | 中 |",
        "| `mastery_criteria` | 上游 `mastery_criteria`，JSON 数组 | 高 |",
        "| `strength` | 上游已标 hard/soft | 高 |",
        "",
        "> 想让 `definition` 变成教材定义原文、`source_ref` 带上页码，需要把 K12-KGraph "
        "的 `evidence` 对齐进来 —— 按施工单只对目标 10 章做，全量不做。",
        "",
    ]
    return "\n".join(L)


# ===========================================================================
# main
# ===========================================================================

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cn", default="data/cn-taxonomy", help="cn-taxonomy 目录")
    ap.add_argument("--db", default=None, help="sqlite 路径（默认 CLASSROOM_DB / 项目默认）")
    ap.add_argument("--k12kg", default="data/k12kgraph", help="K12-KGraph 分科文件目录")
    ap.add_argument("--curation", default="kb_curation", help="人工补充源目录")
    ap.add_argument("--dry-run", action="store_true", help="只校验 + 出报告，不写库")
    ap.add_argument("--report", default="reports/kb_build.md")
    a = ap.parse_args()

    cn_dir = pathlib.Path(a.cn)
    topics_p = cn_dir / "data" / "topics.json"
    deps_p = cn_dir / "data" / "dependencies.json"

    topics = unwrap_list(load_json(topics_p), "topics")
    deps = unwrap_list(load_json(deps_p), "dependencies")
    say(f"[1/4] 读入 topics={len(topics)} deps={len(deps)}")

    std_items = load_standards(cn_dir)
    say(f"[1/4] 课标条目 {len(std_items)} 条")
    nodes, nstat = normalize_nodes(topics, std_items)

    # 第二个来源 K12-KGraph（补充源）：补理科粒度，前缀 k12:
    known_norm = {_norm_name(r["name"]) for r in nodes}
    k12_nodes, k12_edges, kstat = load_k12kg(pathlib.Path(a.k12kg), known_norm)
    if kstat["files"]:
        say(f"[+] K12-KGraph {len(kstat['files'])} 个文件：节点 {kstat['nodes']} 边 {kstat['edges']}"
            f"（同名跳过 {kstat['dup_name']}，断环 {len(kstat.get('broken') or [])}）")
    nodes += k12_nodes

    # 人工补充源（kb_curation/*.json）：单独前缀 cur:，与 cn: 一起入库
    cur_nodes, cur_edges, cstat = load_curation(pathlib.Path(a.curation), {r["id"] for r in nodes})
    if cstat["files"]:
        say(f"[+] 人工补充 {len(cstat['files'])} 个文件：节点 {cstat['nodes']} 边 {cstat['edges']} "
            f"（端点缺失丢弃 {cstat['bad_endpoint']}）")
    nodes += cur_nodes
    edges, estat = normalize_edges(deps, {r["id"] for r in nodes})
    edges += k12_edges + cur_edges
    nstat["total"] = len(nodes)
    estat["total"] = len(edges)
    say(f"[2/4] 节点={nstat['total']} 边={estat['total']} "
        f"断环={len(estat['broken'])} 空名跳过={len(nstat['skipped_empty'])} "
        f"课标依据={nstat['std_hit']}")

    # ---- FATAL 校验门
    if nstat["total"] < MIN_NODES:
        raise SystemExit(
            f"[FATAL] 节点只有 {nstat['total']} 个（下限 {MIN_NODES}）。\n"
            f"        文件选错或上游改版了，拒绝写库。"
        )
    if nstat["dup"]:
        raise SystemExit(f"[FATAL] id 重复 {len(nstat['dup'])} 个：{nstat['dup'][:5]}")
    if estat["total"] == 0:
        raise SystemExit("[FATAL] 一条边都没有 —— 前置链会完全失效，拒绝写库。")

    dst = "dry-run" if a.dry_run else (a.db or "<default>")
    say(f"[3/4] 校验通过 -> {dst}")

    ver = _dt.datetime.now().strftime("cn%Y%m%d.%H%M")
    if not a.dry_run:
        conn = connect(a.db)
        try:
            write(conn, nodes, edges, ver)
            got_n = conn.execute(
                "SELECT COUNT(*) c FROM kp_nodes WHERE id LIKE 'cn:%' OR id LIKE 'k12:%' "
                "OR id LIKE 'cur:%'"
            ).fetchone()["c"]
            got_e = conn.execute(
                "SELECT COUNT(*) c FROM kp_edges WHERE src_kp LIKE 'cn:%' "
                "OR src_kp LIKE 'k12:%' OR src_kp LIKE 'cur:%'").fetchone()["c"]
            kv = conn.execute("SELECT value FROM meta WHERE key='kb_version'").fetchone()
        finally:
            conn.close()
        if got_n != nstat["total"]:
            raise SystemExit(f"[FATAL] 写后节点数对不上：{got_n} != {nstat['total']}")
        say(f"[ok] 库内节点={got_n} 边={got_e} kb_version={kv['value']}")

    out = pathlib.Path(a.report)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        build_report({"nodes": nstat, "edges": estat, "curation": cstat,
                      "k12": kstat}, ver,
                     {"topics": topics_p, "dependencies": deps_p}, a.dry_run),
        encoding="utf-8",
    )
    say(f"[4/4] 报告 -> {out}")


if __name__ == "__main__":
    main()
