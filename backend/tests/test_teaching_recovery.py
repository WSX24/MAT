"""Persistence and bounded context regression tests using isolated account data."""
from contextlib import closing
from dataclasses import replace
import asyncio
import json
from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.teaching import dumps
from backend.tests.test_teaching_integration import (
    BASE, ORIGIN, build_course, consume_classroom, prepare,
    prevent_paid_network, register, rows, start_session,
    teaching_settings, update_profile,
)


def test_new_application_restores_checkpoint_and_same_session(teaching_settings):
    with TestClient(create_app(teaching_settings)) as first:
        register(first)
        _, _, units = build_course(first)
        prepare(first, units[0]["id"])
        started = start_session(first, units[0]["id"])
        session_id = started["session_id"]
        with first.websocket_connect(started["ws_url"], headers={"Origin": ORIGIN}) as ws:
            # Do not acknowledge the current narration. The process boundary
            # must preserve the real runner's state before this lesson ends.
            for _ in range(100):
                frame = ws.receive_json()
                if frame["kind"] == "segment_start":
                    break
            else:
                raise AssertionError("Actual runner did not start narration")
            ws.send_json({"t": "rate", "value": 0.8})
            for _ in range(100):
                if ws.receive_json().get("kind") == "notify":
                    break
        cookie = first.cookies.get("mat_session")
    checkpoint_before = rows(teaching_settings, "SELECT * FROM sessions WHERE id=?", (session_id,))[0]
    stored = json.loads(checkpoint_before["checkpoint_json"])
    assert stored["rate"] == 0.8
    assert checkpoint_before["completion_reason"] is None
    assert rows(teaching_settings, "SELECT * FROM classroom_reports") == []
    snapshot_before = rows(teaching_settings, "SELECT * FROM profile_snapshots")
    event_count = len(rows(teaching_settings, "SELECT * FROM classroom_events"))

    # A fresh app owns a new database object, service, runtime, locks and runner.
    with TestClient(create_app(teaching_settings)) as second:
        second.cookies.set("mat_session", cookie)
        assert second.get(BASE + "/auth/me").status_code == 200
        assert second.get(BASE + f"/sessions/{session_id}").json()["status"] == "paused"
        continued = start_session(second, units[0]["id"])
        assert continued["resumed"] is True and continued["session_id"] == session_id
        with second.websocket_connect(continued["ws_url"], headers={"Origin": ORIGIN}) as ws:
            frames = consume_classroom(ws)
        assert frames[-1]["kind"] == "recap"
        assert second.get(BASE + f"/sessions/{session_id}/report").json()["completed"] is True
        assert second.get(BASE + "/me/learning-stats").json()["completed_units"] == 1
    sessions = rows(teaching_settings, "SELECT * FROM sessions")
    assert len(sessions) == 1 and sessions[0]["started_at"] == checkpoint_before["started_at"]
    assert sessions[0]["elapsed_sec"] >= checkpoint_before["elapsed_sec"]
    assert rows(teaching_settings, "SELECT * FROM profile_snapshots") == snapshot_before
    assert len(rows(teaching_settings, "SELECT * FROM classroom_events")) > event_count
    assert len(rows(teaching_settings, "SELECT * FROM classroom_reports")) == 1
    assert len(rows(teaching_settings, "SELECT * FROM preparation_jobs")) == 1


def seed_history(connection, owner, course_id, knowledge, record_id, details, created_at):
    """Seed completed historical facts without invoking models or other jobs."""
    unit_id, session_id = "history-unit-" + record_id, "history-session-" + record_id
    connection.execute("INSERT INTO units(id,course_id,title,order_index,plan_unit_id,knowledge_json) VALUES(?,?,?,?,?,?)", (unit_id, course_id, record_id, 1000 + int(record_id.rsplit("-", 1)[-1]), record_id, dumps(knowledge)))
    connection.execute("INSERT INTO sessions(id,owner_user_id,unit_id,profile_id,status,started_at,completion_reason) VALUES(?,?,?,?,'ended',?,'natural_completion')", (session_id, owner, unit_id, owner, created_at))
    connection.execute("INSERT INTO learning_records VALUES(?,?,?,?,?,?,?,?)", (record_id, owner, course_id, unit_id, session_id, dumps(knowledge), dumps(details), created_at))


def test_profile_snapshot_filters_related_owned_history_and_bounds_context(teaching_settings):
    with TestClient(create_app(teaching_settings)) as client:
        owner = register(client)["id"]
        update_profile(client, stage="高中", grade="高一", preference_notes="课程表达偏好" * 30,
                       subject_profiles=[{"subject": "物理", "ability_ratings": {"modeling": 1}},
                                         {"subject": "数学", "ability_ratings": {"calculation": 5}}])
        _, course, units = build_course(client)
        with TestClient(create_app(teaching_settings)) as other:
            foreign_owner = register(other, "history-other@example.com")["id"]
            _, foreign_course, _ = build_course(other)
        knowledge = json.loads(rows(teaching_settings, "SELECT knowledge_json FROM units WHERE id=?", (units[0]["id"],))[0]["knowledge_json"])
        assert knowledge
        long_details = {
            "elapsed_sec": 60, "qa_count": 12, "reexplain_count": 2,
            "summary": "相关课程报告" * 100,
            "qa_pairs": [{"q": "相关提问" * 100, "a": "课堂实际回答" * 300} for _ in range(12)],
            "transcript": "不应整份输入的完整讲稿" * 10000,
        }
        with closing(sqlite3.connect(teaching_settings.database_path)) as connection, connection:
            connection.execute("PRAGMA foreign_keys=ON")
            for index in range(12):
                seed_history(connection, owner, course["id"], knowledge, f"related-{index}", long_details, f"2026-01-{index+1:02}T00:00:00Z")
            seed_history(connection, owner, course["id"], ["与本节完全无关的知识"], "unrelated-99", {"summary": "UNRELATED_RECORD_MARKER"}, "2099-01-01T00:00:00Z")
            seed_history(connection, foreign_owner, foreign_course["id"], knowledge, "foreign-98", {"summary": "FOREIGN_RECORD_MARKER"}, "2099-01-01T00:00:00Z")
        prepare(client, units[0]["id"])
    snapshot = rows(teaching_settings, "SELECT * FROM profile_snapshots")[0]
    payload = json.loads(snapshot["payload_json"])
    records = payload["learning_records"]
    assert records and len(records) <= 10
    assert all(item["id"].startswith("related-") for item in records)
    assert records[0]["id"] == "related-11"
    assert "FOREIGN_RECORD_MARKER" not in snapshot["payload_json"]
    assert "UNRELATED_RECORD_MARKER" not in snapshot["payload_json"]
    assert "transcript" not in snapshot["payload_json"]
    assert len(snapshot["payload_json"]) <= 6000
    assert payload["learning_stats"]["related_lessons"] == len(records)
    assert payload["learning_stats"]["qa_count"] == 12 * len(records)
    assert json.loads(snapshot["sources_json"]) == [item["id"] for item in records]
    assert [item["subject"] for item in payload["student"]["subject_profiles"]] == ["物理"]
    assert all(len(item["details"]["qa_pairs"]) <= 3 for item in records)


def test_online_pipeline_accepts_exact_unit_deliverable_without_paid_subprocess(teaching_settings, monkeypatch):
    """Exercise online orchestration, replacing only the paid render process.

    The resulting PPT is legitimate and named by the actual engine's unit
    resolver. This catches mistakes hidden by the separate offline-PPT branch.
    """
    from backend.app.database import Database
    from backend.app.teaching import TeachingService
    from backend.modules.teaching_flow.classroom import course_builder
    from pptx import Presentation

    with TestClient(create_app(teaching_settings)) as client:
        owner = register(client)["id"]
        _, course_view, units = build_course(client)
        service = TeachingService(Database(teaching_settings.database_path), replace(teaching_settings, teaching_offline=False))
        with service.database.connect() as connection, connection:
            unit = dict(connection.execute("SELECT * FROM units WHERE id=?", (units[0]["id"],)).fetchone())
            course = dict(connection.execute("SELECT * FROM courses WHERE id=?", (course_view["id"],)).fetchone())
            snapshot_id = service._snapshot(connection, owner, unit)
            snapshot = dict(connection.execute("SELECT * FROM profile_snapshots WHERE id=?", (snapshot_id,)).fetchone())
        directory = teaching_settings.storage_root / "online-orchestration-test"
        directory.mkdir()
        invocations = []

        async def process(command, **options):
            invocations.append((command, options))
            run = Path(command[command.index("--resume") + 1])
            assert command[command.index("--unit") + 1] == unit["plan_unit_id"]
            assert json.loads((run / "student_profile.json").read_text(encoding="utf-8")) == json.loads(snapshot["payload_json"])
            planned = course_builder._plan_unit(run, unit)
            assert planned and planned["unit_id"] == unit["plan_unit_id"]
            output = course_builder._unit_deliverable(run, planned)
            output.parent.mkdir(parents=True, exist_ok=True)
            ppt = Presentation()
            ppt.slides.add_slide(ppt.slide_layouts[1]).shapes.title.text = unit["title"]
            ppt.save(output)
            manifest_path = run / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["steps"]["s5_render:" + unit["plan_unit_id"]] = {"ok": True, "artifacts": [str(output)]}
            manifest_path.write_text(dumps(manifest), encoding="utf-8")

            Path(options["stdout_path"]).write_bytes(b"isolated test render completed")
            Path(options["diagnostics_path"]).write_text('{"returncode": 0}', encoding="utf-8")
            return 0

        from backend.app import teaching
        monkeypatch.setattr(teaching, "run_logged_process", process)
        output = asyncio.run(service._generate_ppt({"id": "online-job"}, unit, course, snapshot, directory))
        assert output.is_file() and len(Presentation(str(output)).slides) == 1
        assert len(invocations) == 1
        assert Path(invocations[0][1]["cwd"]).name == "teaching_flow"
        assert "PYTHONPATH" in invocations[0][1]["env"]
        assert Path(invocations[0][1]["stdout_path"]).read_bytes() == b"isolated test render completed"


def test_snapshot_budget_also_bounds_target_knowledge_without_history(teaching_settings):
    """Model-normalized knowledge names can be long even with zero history."""
    with TestClient(create_app(teaching_settings)) as client:
        owner = register(client)["id"]
        _, course, _ = build_course(client)
        service = client.app.state.teaching
        knowledge = [(str(index) + "知" * 200)[:200] for index in range(24)]
        design = {"prerequisites": [(str(index) + "先" * 200)[:200] for index in range(8)]}
        with service.database.connect() as connection, connection:
            connection.execute("INSERT INTO units(id,course_id,title,order_index,plan_unit_id,knowledge_json) VALUES(?,?,?,?,?,?)", ("bounded-context-unit", course["id"], "长知识点边界", 10000, "context", dumps(knowledge)))
            connection.execute("INSERT INTO unit_designs VALUES(?,?,?,?)", ("bounded-context-unit", dumps(design), "test-content-hash", "2026-01-01T00:00:00Z"))
            unit = dict(connection.execute("SELECT * FROM units WHERE id='bounded-context-unit'").fetchone())
            snapshot_id = service._snapshot(connection, owner, unit)
            snapshot = dict(connection.execute("SELECT * FROM profile_snapshots WHERE id=?", (snapshot_id,)).fetchone())
        assert len(snapshot["payload_json"]) <= 6000
        assert json.loads(snapshot["payload_json"])["target_knowledge"]


def test_classroom_wires_configured_tts_and_restores_voice_rate(teaching_settings, monkeypatch):
    from backend.modules.teaching_flow.classroom import speech
    calls = []

    class RecordingTTS:
        # Do not synthesize or contact the online provider. This test verifies
        # the runtime passes real configuration and owns a rate-aware factory.
        enabled = False

        def __init__(self, enabled, voice, rate, cache_dir):
            calls.append((enabled, voice, rate, Path(cache_dir)))

    monkeypatch.setattr(speech, "TTS", RecordingTTS)
    with TestClient(create_app(teaching_settings)) as client:
        register(client)
        _, _, units = build_course(client)
        prepare(client, units[0]["id"])
        service = client.app.state.teaching
        original_settings = service.engine_settings
        monkeypatch.setattr(service, "engine_settings", lambda cache: replace(original_settings(cache), tts_enabled=True))
        started = start_session(client, units[0]["id"])
        with client.websocket_connect(started["ws_url"], headers={"Origin": ORIGIN}) as ws:
            for _ in range(100):
                if ws.receive_json()["kind"] == "segment_start":
                    break
            ws.send_json({"t": "rate", "value": 0.8})
            for _ in range(100):
                frame = ws.receive_json()
                if frame["kind"] == "notify" and "0.8" in frame.get("text", ""):
                    break
            else:
                raise AssertionError("Voice rate change was not applied")
        assert [call[2] for call in calls] == ["+0%", "-20%"]
        resumed = start_session(client, units[0]["id"])
        with client.websocket_connect(resumed["ws_url"], headers={"Origin": ORIGIN}) as ws:
            assert ws.receive_json()["kind"] == "hello"
        assert calls[-1][2] == "-20%"
        assert all(call[0] is True and call[3].is_relative_to(teaching_settings.storage_root) for call in calls)
