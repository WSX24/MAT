"""K0/K1：全局知识库与课程单元的集成回归。

覆盖三条容易“看起来接上了、实际查不到”的路径：
- units.kp_ids → 全局图谱；
- kp 过滤必须在分页之前；
- 用户大纲单元 → 明确的知识库候选绑定。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.modules.teaching_flow.classroom.agents.assistant import kp_graph as G  # noqa: E402
from backend.modules.teaching_flow.classroom.app.routes import analysis as analysis_routes  # noqa: E402
from backend.modules.teaching_flow.classroom.app.routes import questions as question_routes  # noqa: E402
from backend.modules.teaching_flow.classroom.store import db, kb_repo, repo, repo_assistant as ra  # noqa: E402


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("CLASSROOM_DB", str(tmp_path / "kb.sqlite"))
    c = db.init_db()
    yield c
    c.close()


def _kp(c, kp: str, name: str, *, course_id=None, unit_id=None):
    c.execute(
        "INSERT INTO kp_nodes(id,course_id,unit_id,name,aliases,kind,order_index,"
        "definition,subject_family,node_type,source_ref) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (kp, course_id, unit_id, name, "[]", "semantic", 0,
         name + "的定义", "science", "concept", "教材：测试章"),
    )


def _course_with_mapping(c, kp_ids=("cn:a", "cn:b", "cn:c")):
    repo.upsert_course(c, {"id": "c1", "title": "测试课"})
    repo.upsert_unit(c, {"id": "u1", "course_id": "c1", "chapter": "第一章",
                         "title": "测试单元", "order_index": 1, "kp_ids": list(kp_ids)})
    for kp in kp_ids:
        _kp(c, kp, kp.split(":")[-1])
    c.execute("INSERT INTO kp_edges(src_kp,dst_kp,kind,strength) VALUES('cn:a','cn:b','prerequisite','hard')")
    c.execute("INSERT INTO kp_edges(src_kp,dst_kp,kind,strength) VALUES('cn:b','cn:c','prerequisite','soft')")
    _kp(c, "cn:outside", "不应带出")
    c.execute("INSERT INTO kp_edges(src_kp,dst_kp,kind,strength) VALUES('cn:c','cn:outside','prerequisite','soft')")
    c.commit()


def test_global_graph_reads_units_kp_ids(conn):
    _course_with_mapping(conn)
    nodes = G.nodes_of_course(conn, "c1")
    assert [n["id"] for n in nodes] == ["cn:a", "cn:b", "cn:c"]
    assert G.semantic_kps(conn, "u1") == ["cn:a", "cn:b", "cn:c"]
    # cn:outside 不应被带入本课程子图
    assert {(e["src_kp"], e["dst_kp"]) for e in G.edges_of_course(conn, "c1")} == {
        ("cn:a", "cn:b"), ("cn:b", "cn:c")
    }
    payload = analysis_routes.kp_graph(course_id="c1", conn=conn)
    assert payload["totals"] == {"nodes": 3, "edges": 2}


def test_unit_graph_uses_mapping_not_node_unit_id(conn):
    _course_with_mapping(conn)
    payload = analysis_routes.kp_graph(unit_id="u1", conn=conn)
    assert payload["totals"]["nodes"] == 3
    # 全局节点的 unit_id 为 NULL，但路由仍能按 units.kp_ids 返回它们
    assert all(n["unit_id"] is None for n in payload["nodes"])


def test_unmapped_course_falls_back_to_legacy_labels(conn):
    repo.upsert_course(conn, {"id": "legacy", "title": "旧课"})
    repo.upsert_unit(conn, {"id": "legacy-u", "course_id": "legacy",
                            "title": "旧单元", "order_index": 1})
    _kp(conn, "old-kp", "旧标签", course_id="legacy", unit_id="legacy-u")
    conn.commit()
    assert G.semantic_kps(conn, "legacy-u") == ["old-kp"]
    assert [n["id"] for n in G.nodes_of_course(conn, "legacy")] == ["old-kp"]


def test_upsert_unit_preserves_mapping_on_rescan(conn):
    _course_with_mapping(conn, ["cn:a"])
    repo.upsert_unit(conn, {"id": "u1", "course_id": "c1", "chapter": "改名",
                            "title": "重扫", "order_index": 1})
    assert kb_repo.kp_ids_for_unit(conn, "u1") == ["cn:a"]
    repo.set_unit_kps(conn, "u1", [])
    assert kb_repo.kp_ids_for_unit(conn, "u1") == []


def _question(c, qid: str, kp: str):
    ra.insert_question(c, {
        "id": qid, "type": "choice", "stem": qid,
        "options": [{"key": "A", "text": "对"}, {"key": "B", "text": "错"}],
        "answer_key": "A", "answer": "对", "kp": [kp],
        "difficulty": "easy", "score": 5, "source": "imported",
        "status": "available", "quality_flag": "ok",
    })


def test_kp_filter_happens_before_limit(conn):
    # 先插入大量其他知识点的题，复现“目标题不在第一批”的旧故障。
    for i in range(200):
        _question(conn, f"bank:o{i:03d}", "cn:other")
    for i in range(4):
        _question(conn, f"bank:t{i}", "cn:target")
    conn.commit()
    for limit in (1, 10, 50, 200):
        rows = ra.list_questions(conn, kp="cn:target", limit=limit)
        assert len(rows) == min(4, limit)
        assert all("cn:target" in r["kp"] for r in rows)
    payload = question_routes.list_questions(kp="cn:target", limit=1, conn=conn)
    assert len(payload["items"]) == 1
    assert payload["total"] == 4


def test_questions_for_kps_filters_before_pagination(conn):
    test_kp_filter_happens_before_limit(conn)
    rows = kb_repo.questions_for_kps(conn, ["cn:target"], limit=2)
    assert len(rows) == 2
    assert all("cn:target" in r["kp"] for r in rows)


def test_attach_outline_uses_explicit_kb_matches(conn):
    _kp(conn, "cn:cnm_h219", "导数的几何意义")
    _kp(conn, "k12:math_xzxbx2_rjb_cpt36", "切线斜率")
    _kp(conn, "k12:math_bx1_rjb_cpt39", "对应关系")
    outline = {
        "subject": "数学",
        "chapters": [{"id": "ch01", "units": [{
            "id": "u1", "title": "切线斜率与导数值的对应关系",
            "knowledge_points": ["切线斜率", "导数的几何意义"],
        }]}],
    }
    out = kb_repo.attach_outline_kps(conn, outline)
    unit = out["chapters"][0]["units"][0]
    assert unit["kp_ids"] == ["k12:math_xzxbx2_rjb_cpt36", "cn:cnm_h219"]
    assert unit["knowledge_points"] == ["切线斜率", "导数的几何意义"]
    assert "k12:math_bx1_rjb_cpt39" not in unit["kp_ids"]


def test_attach_outline_preserves_manual_choice_and_unresolved(conn):
    _kp(conn, "cn:a", "手工知识点")
    outline = {"subject": "数学", "chapters": [{"id": "c", "units": [
        {"id": "u1", "title": "已人工选择", "kp_ids": ["cn:a"],
         "knowledge_points": ["不应被覆盖"]},
        {"id": "u2", "title": "库里没有的内容XYZ", "knowledge_points": ["自写内容"]},
    ]}]}
    out = kb_repo.attach_outline_kps(conn, outline)
    assert out["chapters"][0]["units"][0]["knowledge_points"] == ["不应被覆盖"]
    assert out["chapters"][0]["units"][1]["kp_ids"] == []
    assert out["chapters"][0]["units"][1]["knowledge_points"] == ["自写内容"]


def test_set_unit_kps_rejects_unknown_id(conn):
    _course_with_mapping(conn, ["cn:a"])
    with pytest.raises(Exception) as exc:
        analysis_routes.set_unit_kps("u1", analysis_routes.UnitKpsIn(kp_ids=["cn:nope"]), conn)
    assert "不存在" in str(exc.value)
    assert kb_repo.kp_ids_for_unit(conn, "u1") == ["cn:a"]


def test_prepare_unit_dependency_reads_unit_kp_ids():
    """K2 入口：备料适配层把 unit_row.kp_ids 解析后传给内容管线。"""
    from backend.modules.teaching_flow.classroom.app import deps

    assert deps._unit_kp_ids({"kp_ids": '["cn:a", "k12:b", "cn:a", ""]'}) == ["cn:a", "k12:b"]
    assert deps._unit_kp_ids({"kp_ids": ["cur:c", "cn:a"]}) == ["cur:c", "cn:a"]
    assert deps._unit_kp_ids({"kp_ids": None}) == []
    assert deps._unit_kp_ids({}) == []


def test_prepare_unit_dependency_forwards_kp_ids(tmp_path, monkeypatch):
    """真实备料入口用到 materialize 时，kp_ids 不能在半路被丢掉。"""
    from backend.modules.teaching_flow.classroom.app import deps
    from backend.modules.teaching_flow.classroom.studio import materialize

    pptx = tmp_path / "映射单元.pptx"
    pptx.write_bytes(b"placeholder")
    seen: dict = {}

    def fake_prepare(pptx_path, *, deck_root=None, force=False, settings=None, kp_ids=None):
        seen.update(pptx_path=pptx_path, force=force, kp_ids=kp_ids)
        return {"ok": True, "deck_ready": True, "plan_ready": True, "plan_source": "llm",
                "degraded": False, "slides": 3, "est_sec": 12.0, "warnings": [],
                "deck_id": "deck-demo"}

    monkeypatch.setattr(materialize, "prepare_unit", fake_prepare)
    out = deps.prepare_unit({"pptx_path": str(pptx), "kp_ids": '["cn:a", "k12:b"]',
                             "title": "映射单元", "slides": 3, "est_sec": 12.0})

    assert seen["pptx_path"] == pptx
    assert seen["kp_ids"] == ["cn:a", "k12:b"]
    assert out["ok"] is True and out["deck_id"] == "deck-demo"
