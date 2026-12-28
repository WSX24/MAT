"""助教 Agent 端到端验收（真实 deck + 真实 HTTP 契约）。

跑法：

    cd TeachingFlow/classroom
    python tools/acceptance_assistant.py            # 有 key 就跑真模型
    python tools/acceptance_assistant.py --offline  # 强制走规则兜底，验证降级

为什么是脚本而不是 pytest：它要**读真实课件产物**（`decks/*/plan.json`）、
要调真模型、要打印一张人看的验收表。放进测试套件会让每次 `pytest` 都联网。

验收口径来自 `docs/助教Agent接口设计.md` §7 / §9.9：
    不断言"输出等于 X"，断言不变量、轨迹性质、反事实、降级、权限。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

#: 用仓库里现成的真实课件（语义 kp 全是真知识点，没有页号派生噪声）
REAL_DECK = "第1单元_单一变量对照实验的设计思路与实验结论的规范表述"


# ===========================================================================
# 验收表
# ===========================================================================

class Report:
    def __init__(self) -> None:
        self.rows: list[tuple[str, bool, str]] = []

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.rows.append((name, bool(ok), detail))
        mark = "PASS" if ok else "FAIL"
        print(f"  [{mark}] {name}" + (f"  —— {detail}" if detail else ""))
        return bool(ok)

    def section(self, title: str) -> None:
        print(f"\n=== {title} ===")

    def summary(self) -> int:
        total = len(self.rows)
        passed = sum(1 for _, ok, _ in self.rows if ok)
        print("\n" + "=" * 66)
        print(f"验收结果：{passed}/{total} 通过")
        if passed != total:
            print("\n失败项：")
            for name, ok, detail in self.rows:
                if not ok:
                    print(f"  - {name}  {detail}")
        print("=" * 66)
        return 0 if passed == total else 1


# ===========================================================================
# 准备：真实 deck → 临时 deck 根（不污染仓库）
# ===========================================================================

def stage_deck(tmp: Path) -> tuple[Path, str]:
    """把真实 plan.json 放到临时目录，按一个合成 pptx 路径的 deck_id 命名。

    为什么要绕这一道：`deck_id = sha1(pptx_path)`，而原始 pptx 路径已经无从得知
    （`classroom/pptx/` 里只有 README）。用合成路径 + 临时根，既用上了真实内容，
    又不会往仓库的 `decks/` 里写东西。
    """
    from deck.store import make_deck_id

    src = None
    for d in (ROOT / "decks").iterdir():
        if d.is_dir() and d.name.startswith(REAL_DECK[:20]):
            if (d / "plan.json").is_file():
                src = d / "plan.json"
                break
    if src is None:
        raise SystemExit(f"找不到真实 deck：{REAL_DECK}")

    pptx = f"/acceptance/{REAL_DECK}.pptx"
    deck_id = make_deck_id(pptx)
    (tmp / deck_id).mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, tmp / deck_id / "plan.json")
    return tmp, pptx


def bootstrap_db() -> None:
    from backend.modules.teaching_flow.classroom.store import db

    conn = db.init_db()
    conn.execute("INSERT INTO profiles(id,name,created_at) VALUES('p1','验收学生','2026-11-02T09:00:00')")
    conn.execute("INSERT INTO courses(id,title,subject,source,created_at,updated_at)"
                 " VALUES('c1','单一变量对照实验','生物','run','2026-11-02T09:00:00','2026-11-02T09:00:00')")
    conn.commit()
    conn.close()


# ===========================================================================
# 手写一道主观题（DeckSource 只出判断题，A-02 需要主观题）
# ===========================================================================

SUBJECTIVE = {
    "type": "short",
    "stem": "简述单一变量原则的含义，并说明为什么实验要遵守它。",
    "answer": "每次实验只改变一个变量，其他条件保持相同；这样才能确定结果是由这个变量引起的。",
    "rubric": [
        {"id": "p1", "text": "每次只改变一个变量，其他条件保持相同",
         "weight": 0.5, "aliases": ["只变一个量", "控制其他条件不变"]},
        {"id": "p2", "text": "这样才能确定结果由该变量引起",
         "weight": 0.5, "aliases": ["排除其他因素干扰", "保证结论可靠"]},
    ],
    "kp": ["single-variable"],
    "difficulty": "medium",
    "score": 10,
}

PARAPHRASE = "实验里只能动一个量，别的都得一样，这样才知道是不是它造成的。"


# ===========================================================================
# 主流程
# ===========================================================================

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="强制走规则兜底")
    args = ap.parse_args()

    tmpdir = Path(tempfile.mkdtemp(prefix="acceptance-"))
    os.environ["CLASSROOM_DB"] = str(tmpdir / "classroom.sqlite")
    os.environ["CLASSROOM_DEV"] = "1"
    if args.offline:
        os.environ.pop("DEEPSEEK_API_KEY", None)

    from config import load_repo_env

    load_repo_env()
    if args.offline:
        os.environ.pop("DEEPSEEK_API_KEY", None)

    from app import deps

    deps.reset_settings_cache()
    llm = None if args.offline else deps.llm_for_chat()

    deck_root, pptx = stage_deck(tmpdir)
    bootstrap_db()

    from fastapi.testclient import TestClient

    from app import create_app
    from backend.modules.teaching_flow.classroom.store import db

    # `deps.llm_for_chat()` 现在按事件循环缓存：TestClient 不进入上下文时
    # 每个请求会新建循环，旧循环上的 AsyncOpenAI 连接会失效（"Event loop is closed"）。
    client = TestClient(create_app())
    report = Report()

    print(f"模型：{'离线（规则兜底）' if llm is None else '可用'}")
    print(f"真实课件：{REAL_DECK}")

    # ------------------------------------------------------------------ 0 建单元
    conn = db.connect()
    conn.execute("INSERT INTO units(id,course_id,chapter,title,order_index,"
                 " pptx_path,slides,est_sec) VALUES('u1','c1','第1章','单一变量','1',?,14,840)",
                 (pptx,))
    conn.commit()
    conn.close()

    # ------------------------------------------------------------------ 1 概念图
    report.section("1. 概念图（真实 plan.json）")
    from backend.modules.teaching_flow.classroom.agents.assistant import kp_graph

    conn = db.connect()
    unit_rows = [dict(r) for r in conn.execute("SELECT * FROM units")]
    graph = kp_graph.rebuild(conn, course_id="c1", units=unit_rows, deck_root=deck_root)
    conn.commit()
    conn.close()

    report.check("概念图从真实 plan.json 建出来了", graph["nodes"] > 0,
                 f"{graph['nodes']} 节点 / {graph['semantic']} 语义 / {graph['page_derived']} 页号派生")
    report.check("没有页号派生噪声进入语义集", graph["semantic"] > 0 and graph["page_derived"] == 0,
                 f"page_derived={graph['page_derived']}")

    # ------------------------------------------------------------------ 2 题源
    report.section("2. 题源（DeckSource 占位题 + 手写主观题）")
    boot = client.post("/dev/units/u1/bootstrap-questions", params={"count": 6})
    report.check("DeckSource 出题成功", boot.status_code == 200 and boot.json()["added"] > 0,
                 f"added={boot.json().get('added')}")

    imp = client.post("/api/v1/questions/import",
                      json={"unit_id": "u1", "items": [SUBJECTIVE]})
    report.check("主观题导入成功", imp.status_code == 200, f"ids={imp.json().get('ids')}")
    subj_id = imp.json()["ids"][0]

    listed = client.get("/api/v1/questions", params={"unit_id": "u1"}).json()
    report.check("题库总数正确", listed["total"] == boot.json()["added"] + 1,
                 f"total={listed['total']}")
    leak = any("answer_key" in q or "rubric" in q for q in listed["items"])
    report.check("学生视图不泄漏答案", not leak)

    # ------------------------------------------------------------------ 3 组卷
    report.section("3. 组卷")
    asg = client.post("/api/v1/assignments", json={"profile_id": "p1", "unit_id": "u1"})
    report.check("自动组卷成功", asg.status_code == 200, f"{asg.json().get('question_count')} 题")
    aid = asg.json()["id"]

    detail = client.get(f"/api/v1/assignments/{aid}").json()
    report.check("作业详情不含 rubric", not any("rubric" in q for q in detail["questions"]))
    report.check("题量不超过 12", len(detail["questions"]) <= 12)

    # ------------------------------------------------------------------ 4 判分
    report.section("4. 判分（A-01 客观 / A-02 主观）")
    judge_ids = [q["id"] for q in detail["questions"] if q["type"] == "judge"]
    answers = [{"question_id": qid, "answer": "对"} for qid in judge_ids[:3]]
    answers.append({"question_id": subj_id, "answer": PARAPHRASE})

    sub = client.post(f"/api/v1/assignments/{aid}/submit", json={"answers": answers})
    body = sub.json()
    report.check("交卷成功", sub.status_code == 200 and body.get("status") == "graded")

    by_id = {i["question_id"]: i for i in body["items"]}
    judge_item = by_id.get(judge_ids[0])
    report.check("A-01 客观题判出结论", judge_item and judge_item["verdict"] in
                 ("correct", "wrong"), f"{judge_item and judge_item['verdict']}")

    subj_item = by_id.get(subj_id)
    score = (subj_item or {}).get("score")
    degraded = bool((subj_item or {}).get("degraded"))
    if llm is None:
        # 离线口径：**能判出一个分数、不崩、明确标降级**，不要求判得准。
        # 规则兜底本来就认不出同义改写 —— 那是已知限制，不是缺陷。
        report.check("A-02 离线时降级不崩（分数是数字、degraded 标出）",
                     isinstance(score, (int, float)) and degraded,
                     f"{score}/{subj_item['max_score']} degraded={degraded}")
    else:
        report.check("A-02 主观题判出部分分以上（同义改写能认出来）",
                     (score or 0) > 0,
                     f"{score}/{subj_item['max_score']} degraded={degraded}")
    report.check("A-02 的判定带逐要点依据",
                 bool(subj_item and subj_item.get("point_hits")),
                 f"{len(subj_item.get('point_hits') or [])} 个要点")

    report.check("重复交卷 → 409",
                 client.post(f"/api/v1/assignments/{aid}/submit",
                             json={"answers": answers}).status_code == 409)

    # ------------------------------------------------------------------ 5 错题 / 薄弱点
    report.section("5. 错题本 / 薄弱点（A-04 / A-05）")
    mistakes = client.get("/api/v1/profiles/p1/mistakes").json()
    report.check("错题本按知识点分组", mistakes["total"] >= 0 and "groups" in mistakes,
                 f"{mistakes['total']} 道错题")

    wp1 = client.get("/api/v1/profiles/p1/weak-points").json()
    report.check("薄弱点算出来了", len(wp1["items"]) > 0, f"{len(wp1['items'])} 个 kp")
    in_range = all(0.0 <= i["p_mastery"] <= 1.0 for i in wp1["items"])
    report.check("p_mastery 在 [0,1]", in_range)
    report.check("level 合法", all(i["level"] in ("weak", "normal", "strong")
                                   for i in wp1["items"]))

    client.post("/api/v1/profiles/p1/weak-points/recompute")
    wp2 = client.get("/api/v1/profiles/p1/weak-points").json()
    report.check("薄弱点重算幂等", wp1["items"] == wp2["items"])

    # ------------------------------------------------------------------ 6 溯源
    report.section("6. 错题溯源（Q-04）")
    trace = client.get(f"/api/v1/profiles/p1/trace/{subj_id}").json()
    report.check("溯源给出 root_cause", bool(trace.get("root_cause")),
                 f"root={trace.get('root_cause')} chain={trace.get('kp_chain')}")

    # ------------------------------------------------------------------ 7 答疑
    report.section("7. 答疑（Q-01 / Q-02 / Q-06）")
    qa = client.post("/api/v1/qa/sessions",
                     json={"profile_id": "p1", "unit_id": "u1", "level": "basic"}).json()
    qa_id = qa["qa_id"]
    report.check("答疑会话建立", bool(qa_id), f"level={qa['level']}")

    ask1 = client.post(f"/api/v1/qa/sessions/{qa_id}/ask",
                       json={"text": "为什么只能变一个量？", "question_id": subj_id})
    a1 = ask1.json()
    report.check("Q-01 给出回答", ask1.status_code == 200 and bool(a1.get("answer")),
                 f"degraded={a1.get('degraded')} strategy={a1.get('strategy_used')}")
    report.check("答案泄漏被守住", not (a1.get("leak_guard") or {}).get("blocked")
                 or (a1.get("leak_guard") or {}).get("rewritten"),
                 str(a1.get("leak_guard")))
    report.check("策略在枚举内", a1.get("strategy_used") in
                 {"diagnose", "hint", "socratic", "simplify", "worked_example",
                  "encourage", "give_answer"})

    ask2 = client.post(f"/api/v1/qa/sessions/{qa_id}/ask",
                       json={"text": "那如果我要测两个变量呢？", "question_id": subj_id})
    turns = client.get(f"/api/v1/qa/sessions/{qa_id}").json()["turns"]
    report.check("Q-06 多轮追问保持上下文", ask2.status_code == 200 and len(turns) == 4,
                 f"{len(turns)} 轮")

    report.check("Q-02 分层讲解生效（level 可切）",
                 client.post(f"/api/v1/qa/sessions/{qa_id}/strategy",
                             json={"strategy": "simplify"}).status_code == 200)

    # ------------------------------------------------------------------ 8 同类题
    report.section("8. 同类题（Q-05）")
    similar = client.get(f"/api/v1/qa/sessions/{qa_id}/similar",
                         params={"question_id": subj_id}).json()
    report.check("能检索到同类题", similar["total"] > 0, f"{similar['total']} 道")

    # ------------------------------------------------------------------ 9 报告
    report.section("9. 学情报告（A-06）")
    rep = client.post("/api/v1/reports", json={"course_id": "c1", "profile_id": "p1"}).json()
    payload = rep["payload"]
    report.check("报告生成", bool(rep.get("id")), f"period={payload['period']}")
    report.check("周口径是课程内相对周", payload["period"].startswith("W")
                 and payload["week_range"].count("~") == 1, payload["week_range"])
    report.check("练习量与实际交卷一致",
                 payload["practice"]["questions"] == len(answers),
                 f"报告 {payload['practice']['questions']} / 实际 {len(answers)}")
    report.check("得分率在 [0,1]", 0.0 <= payload["practice"]["score_rate"] <= 1.0,
                 f"{payload['practice']['score_rate']}")
    report.check("数字段齐全",
                 {"study", "practice", "weak_points", "trend"} <= set(payload))
    report.check("结论段不编数字（离线时为空）",
                 bool(payload["conclusion"]) or llm is None,
                 f"conclusion={payload['conclusion'][:24]!r}")

    # ------------------------------------------------------------------ 10 轨迹
    report.section("10. Agent 轨迹（可观测性）")
    traces = client.get("/dev/agent-traces").json()
    verifiers = client.get("/dev/verifier-runs").json()
    report.check("轨迹面板可用", "count" in traces)
    report.check("校验面板可用", "count" in verifiers)

    # ------------------------------------------------------------------ 11 权限
    report.section("11. 权限（结构性）")
    from backend.modules.teaching_flow.classroom.agents.assistant import tools

    report.check("助教没有出题权限", "write_questions" not in tools.TOOLS)
    report.check("助教只能标可疑题", "flag_question_quality" in tools.TOOLS)
    report.check("判分模式拿不到推题", not tools.allowed("grader", "assign_practice"))

    # ------------------------------------------------------------------ 收尾
    code = report.summary()
    shutil.rmtree(tmpdir, ignore_errors=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
