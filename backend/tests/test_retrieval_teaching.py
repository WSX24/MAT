"""Real HTTP/SQLite/PPT/script integration with deterministic retrieval vectors."""
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.teaching import dumps
from backend.tests.test_retrieval import MemoryIndex, TestEncoder
from backend.tests.test_teaching_recovery import seed_history
from backend.tests.test_teaching_integration import (
    BASE, ORIGIN, build_course, consume_classroom, prepare, register, rows,
    start_session, teaching_settings,
)


def application(settings):
    app = create_app(replace(settings,retrieval_enabled=True))
    app.state.teaching.retrieval.encoder = TestEncoder()
    app.state.teaching.retrieval.index = MemoryIndex()
    return app


def test_semantic_history_enters_frozen_ppt_and_script_inputs(teaching_settings):
    app = application(teaching_settings)
    with TestClient(app) as client:
        owner = register(client)["id"]
        _, course, units = build_course(client)
        target = units[0]["id"]
        with app.state.database.connect() as connection,connection:
            connection.execute("UPDATE units SET knowledge_json=? WHERE id=?",(dumps(["次氯酸的性质：弱酸性、强氧化性、漂白性"]),target))
            seed_history(connection,owner,course["id"],["次氯酸的性质"],"related-1",
                {"summary":"HISTORY_EVIDENCE 次氯酸具有氧化性和漂白性", "elapsed_sec":180,"qa_count":2},"2026-01-01T00:00:00Z")
        retrieval = app.state.teaching.retrieval
        original = retrieval.select

        async def select_with_later_changes(sources,queries):
            # Same request, after context capture: these must never enter it.
            with app.state.database.connect() as connection,connection:
                seed_history(connection,owner,course["id"],["次氯酸的性质"],"late-2",
                    {"summary":"LATE_HISTORY_MUST_NOT_ENTER 次氯酸具有氧化性"},"2026-01-01T00:00:00Z")
                connection.execute("UPDATE student_profiles SET grade='LATER_PROFILE',revision=revision+1 WHERE user_id=?",(owner,))
            return await original(sources,queries)

        retrieval.select = select_with_later_changes
        result = prepare(client,target)
        snapshot = rows(teaching_settings,"SELECT * FROM profile_snapshots")[0]
        payload = json.loads(snapshot["payload_json"])
        assert json.loads(snapshot["sources_json"]) == ["related-1"]
        assert payload["learning_records"][0]["details"]["matched_excerpts"]
        assert payload["learning_stats"] == {"related_lessons":1,"qa_count":2,"study_sec":180}
        assert "LATE_HISTORY_MUST_NOT_ENTER" not in snapshot["payload_json"]
        assert payload["student"]["grade"] != "LATER_PROFILE"
        policy = json.loads(snapshot["selection_policy_json"])
        assert policy["method"] == "chroma_semantic" and policy["hits"]
        assert policy["allowed_record_ids"] == ["related-1"]
        job = rows(teaching_settings,"SELECT * FROM preparation_jobs")[0]
        path = Path(job["work_dir"])
        assert json.loads((path/"student_profile.json").read_text(encoding="utf-8")) == payload
        plan = json.loads((Path(job["deck_dir"])/"plan.json").read_text(encoding="utf-8"))
        assert plan["student_context"] == payload
        assert plan["profile_snapshot_id"] == snapshot["id"]
        # Exercise the exact S4 prompt background loader without paid LLM calls.
        from backend.modules.teaching_flow.steps.s4_outline import student_context
        assert "HISTORY_EVIDENCE" in student_context(SimpleNamespace(dir=path))
        assert result["job"]["status"] == "succeeded"


def test_natural_completion_registers_one_durable_index_job(teaching_settings):
    app = application(teaching_settings)
    with TestClient(app) as client:
        owner = register(client)["id"]
        _, _, units = build_course(client)
        prepare(client,units[0]["id"])
        started = start_session(client,units[0]["id"])
        with client.websocket_connect(started["ws_url"],headers={"Origin":ORIGIN}) as ws:
            consume_classroom(ws)
        report = client.get(BASE+f"/sessions/{started['session_id']}/report").json()
        assert report["completed"] is True
        app.state.classroom._complete(owner,started["session_id"],"natural_completion",report)
        jobs = rows(teaching_settings,"SELECT * FROM learning_index_jobs")
        assert len(jobs) == 1
        assert jobs[0]["record_id"] == rows(teaching_settings,"SELECT id FROM learning_records")[0]["id"]
        assert client.get(BASE+"/me/learning-stats").json()["completed_units"] == 1
