"""Unified teaching regression tests: temporary DB/storage and no paid calls.

The offline mode must produce a real PPTX, parse it and drive the actual runner.
It is deliberately distinguished from testing the visual quality of an LLM deck.
"""
from contextlib import closing
from copy import deepcopy
import hashlib
import json
import socket
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.app.config import Settings
from backend.app.main import create_app
from backend.app.security import hash_password, token_hash

BASE = "/api/v1"
ORIGIN = "http://127.0.0.1:5173"
PASSWORD = "teaching-test-password"
BUILDER = "/course-builder/sessions"


@pytest.fixture(autouse=True)
def prevent_paid_network(monkeypatch):
    """Allow the event loop's loopback socketpair, reject external connections."""
    original = socket.socket.connect

    def connect(sock, address):
        if isinstance(address, tuple) and address[0] not in {"127.0.0.1", "::1", "localhost"}:
            raise AssertionError("Teaching regression tests must not contact external services")
        return original(sock, address)

    monkeypatch.setattr(socket.socket, "connect", connect)


@pytest.fixture
def teaching_settings(tmp_path):
    return Settings(
        database_path=tmp_path / "mat.sqlite",
        secret_key="teaching-integration-secret-at-least-32-characters",
        storage_path=tmp_path / "storage",
        teaching_offline=True,
    )


@pytest.fixture
def client(teaching_settings):
    with TestClient(create_app(teaching_settings)) as value:
        yield value


def write(client, path, payload=None, method="POST", expected_status=None):
    token = client.get(BASE + "/auth/csrf").json()["csrf_token"]
    headers = {"Origin": ORIGIN, "X-CSRF-Token": token}
    if path == "/me/profile" or path.startswith(("/course-builder/", "/units/", "/sessions")):
        me = client.get(BASE + "/auth/me")
        if me.status_code == 200:
            headers["X-Expected-User"] = me.json()["user"]["id"]
    response = client.request(method, BASE + path, json=payload, headers=headers)
    if expected_status is not None:
        assert response.status_code == expected_status, response.text
    return response


def register(client, email="teaching@example.com"):
    response = write(client, "/auth/register", {
        "email": email, "password": PASSWORD, "password_confirm": PASSWORD,
    }, expected_status=201)
    return response.json()["user"]


def update_profile(client, **fields):
    revision = client.get(BASE + "/me/profile").json()["profile_revision"]
    return write(client, "/me/profile", {"expected_revision": revision, **fields}, "PATCH", 200).json()


def wait_builder(client, builder_id, phases, timeout=30):
    deadline = time.monotonic() + timeout
    last = {}
    while time.monotonic() < deadline:
        response = client.get(BASE + BUILDER + "/" + builder_id)
        assert response.status_code == 200, response.text
        last = response.json()
        if last.get("phase") in phases:
            return last
        if last.get("task", {}).get("status") == "failed":
            pytest.fail("Builder failed: " + str(last.get("task")))
        time.sleep(0.02)
    pytest.fail(f"Builder did not reach {phases}: {last}")


def builder_write(client, builder, operation, **fields):
    return write(client, f"{BUILDER}/{builder['id']}/{operation}", {
        "expected_revision": builder["revision"], **fields,
    })


def build_course(client, message="我想学习高中物理必修二，计划两周，每周两课时，从基础开始学习圆周运动。"):
    builder = write(client, BUILDER, {
        "message": message,
    }, expected_status=201).json()
    for _ in range(6):
        if builder["phase"] == "confirming_requirements":
            break
        tools = [item.get("tool") for item in builder.get("messages", []) if item.get("tool")]
        tool = tools[-1] if tools else {}
        questions = tool.get("questions") or []
        answer = next((q["options"][0]["label"] for q in questions if q.get("options")), "有基础，学习两周")
        response = builder_write(client, builder, "messages", text=answer)
        assert response.status_code in {200, 202}, response.text
        builder = response.json()
    assert builder["phase"] == "confirming_requirements", builder
    response = builder_write(client, builder, "confirm-requirements", accepted=True)
    assert response.status_code in {200, 202}, response.text
    builder = wait_builder(client, builder["id"], {"editing_outline"})
    response = builder_write(client, builder, "outline/confirm")
    assert response.status_code in {200, 202}, response.text
    builder = wait_builder(client, builder["id"], {"ready"})
    response = client.get(BASE + "/courses/" + builder["course_id"])
    assert response.status_code == 200, response.text
    course = response.json()
    units = [unit for chapter in course["chapters"] for unit in chapter["units"]]
    assert len(units) >= 2
    return builder, course, units[:2]


def rows(settings, sql, parameters=()):
    with closing(sqlite3.connect(settings.database_path)) as connection:
        connection.row_factory = sqlite3.Row
        return [dict(row) for row in connection.execute(sql, parameters)]


def wait_ppt(client, unit_id, timeout=45):
    deadline = time.monotonic() + timeout
    last = {}
    while time.monotonic() < deadline:
        response = client.get(BASE + f"/units/{unit_id}/ppt")
        assert response.status_code == 200, response.text
        last = response.json()
        job = last.get("job") or {}
        if job.get("status") in {"succeeded", "ready"}:
            return last
        if job.get("status") in {"failed", "interrupted"}:
            pytest.fail("Preparation failed: " + str(last))
        time.sleep(0.03)
    pytest.fail("Preparation timeout: " + str(last))


def prepare(client, unit_id, **fields):
    response = write(client, f"/units/{unit_id}/ppt", fields)
    assert response.status_code in {200, 202}, response.text
    return wait_ppt(client, unit_id)


def test_course_publication_locks_designs_and_never_prepares_ppt(client, teaching_settings):
    register(client)
    builder, course, units = build_course(client)
    assert rows(teaching_settings, "SELECT * FROM preparation_jobs") == []
    designs = rows(teaching_settings, "SELECT * FROM unit_designs WHERE unit_id IN (?,?)", tuple(unit["id"] for unit in units))
    assert len(designs) == 2
    assert all(json.loads(row["design_json"]) for row in designs)
    original = deepcopy(designs)
    response = builder_write(client, builder, "messages", text="请修改已保存的大纲")
    assert response.status_code == 409
    response = builder_write(client, builder, "outline/confirm")
    assert response.status_code in {200, 202, 409}, response.text
    after = rows(teaching_settings, "SELECT * FROM unit_designs WHERE unit_id IN (?,?)", tuple(unit["id"] for unit in units))
    assert after == original
    courses = client.get(BASE + "/courses").json()["items"]
    assert len(courses) == 1 and courses[0]["id"] == course["id"]


def test_teaching_writes_require_csrf_and_expected_account(client, teaching_settings):
    register(client)
    payload = {"message": "学习高中物理必修二"}
    assert client.post(BASE + BUILDER, json=payload).status_code == 403
    token = client.get(BASE + "/auth/csrf").json()["csrf_token"]
    response = client.post(BASE + BUILDER, json=payload, headers={
        "Origin": ORIGIN, "X-CSRF-Token": token, "X-Expected-User": "previous-account",
    })
    assert response.status_code == 409
    assert rows(teaching_settings, "SELECT * FROM course_builder_sessions") == []


def test_manual_out_of_order_generation_requires_confirmation(client, teaching_settings):
    register(client)
    _, _, units = build_course(client)
    response = write(client, f"/units/{units[1]['id']}/ppt", {})
    assert response.status_code == 409
    assert rows(teaching_settings, "SELECT * FROM preparation_jobs") == []
    prepare(client, units[1]["id"], confirm_out_of_order=True)
    jobs = rows(teaching_settings, "SELECT * FROM preparation_jobs")
    assert len(jobs) == 1 and jobs[0]["unit_id"] == units[1]["id"]
    assert client.get(BASE + f"/units/{units[0]['id']}/ppt").status_code == 200
    assert len(rows(teaching_settings, "SELECT * FROM preparation_jobs")) == 1


def test_generation_freezes_click_time_profile_and_uses_real_ppt(client, teaching_settings):
    register(client)
    update_profile(client, stage="高中", grade="高一", preference_notes="点击前的画像",
                   subject_profiles=[{"subject": "物理", "ability_ratings": {"modeling": 1}}])
    _, _, units = build_course(client)
    response = write(client, f"/units/{units[0]['id']}/ppt", {})
    assert response.status_code in {200, 202}, response.text
    snapshots = rows(teaching_settings, "SELECT * FROM profile_snapshots")
    assert len(snapshots) == 1
    frozen = json.dumps(snapshots[0], ensure_ascii=False)
    assert "点击前的画像" in frozen
    update_profile(client, preference_notes="任务受理后的新画像")
    wait_ppt(client, units[0]["id"])
    assert rows(teaching_settings, "SELECT * FROM profile_snapshots") == snapshots
    jobs = rows(teaching_settings, "SELECT * FROM preparation_jobs")
    assert len(jobs) == 1 and jobs[0]["snapshot_id"] == snapshots[0]["id"]
    assert jobs[0]["ppt_status"] == "ready" and jobs[0]["script_status"] == "ready"
    from pptx import Presentation
    pptx_files = list(teaching_settings.storage_root.rglob("*.pptx"))
    assert pptx_files
    assert any(len(Presentation(str(file)).slides) > 0 for file in pptx_files)
    assert list(teaching_settings.storage_root.rglob("deck.json"))
    assert list(teaching_settings.storage_root.rglob("plan.json"))
    hashes = {file: hashlib.sha256(file.read_bytes()).hexdigest() for file in pptx_files}
    duplicate = write(client, f"/units/{units[0]['id']}/ppt", {})
    assert duplicate.status_code in {200, 409}, duplicate.text
    assert len(rows(teaching_settings, "SELECT * FROM preparation_jobs")) == 1
    assert hashes == {file: hashlib.sha256(file.read_bytes()).hexdigest() for file in pptx_files}


def start_session(client, unit_id):
    response = write(client, "/sessions", {"unit_id": unit_id})
    assert response.status_code in {200, 201}, response.text
    return response.json()


def test_script_retry_preserves_existing_ppt_and_original_snapshot(client, teaching_settings, monkeypatch):
    from backend.app.teaching import TeachingService

    register(client)
    update_profile(client, preference_notes="第一次点击生成时的资料")
    _, _, units = build_course(client)
    original_materialize = TeachingService._materialize
    attempts = []

    def fail_once(self, pptx, directory, snapshot):
        attempts.append(snapshot["id"])
        if len(attempts) == 1:
            raise RuntimeError("Intentional script-stage failure in regression test")
        return original_materialize(self, pptx, directory, snapshot)

    monkeypatch.setattr(TeachingService, "_materialize", fail_once)
    response = write(client, f"/units/{units[0]['id']}/ppt", {})
    assert response.status_code in {200, 202}, response.text
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        jobs = rows(teaching_settings, "SELECT * FROM preparation_jobs")
        if jobs and jobs[0]["status"] == "failed":
            break
        time.sleep(0.03)
    else:
        pytest.fail("Injected script failure was not reported")
    assert jobs[0]["ppt_status"] == "ready" and jobs[0]["script_status"] == "failed"
    snapshots = rows(teaching_settings, "SELECT * FROM profile_snapshots")
    ppt_files = list(teaching_settings.storage_root.rglob("*.pptx"))
    hashes = {file: hashlib.sha256(file.read_bytes()).hexdigest() for file in ppt_files}
    assert hashes
    update_profile(client, preference_notes="失败后更新的资料不应影响本次脚本重试")
    response = write(client, f"/units/{units[0]['id']}/script/retry", {})
    assert response.status_code in {200, 202}, response.text
    wait_ppt(client, units[0]["id"])
    retried = rows(teaching_settings, "SELECT * FROM preparation_jobs")
    assert len(retried) == 1 and retried[0]["id"] == jobs[0]["id"]
    assert retried[0]["script_status"] == "ready"
    assert attempts == [snapshots[0]["id"], snapshots[0]["id"]]
    assert rows(teaching_settings, "SELECT * FROM profile_snapshots") == snapshots
    assert hashes == {file: hashlib.sha256(file.read_bytes()).hexdigest() for file in ppt_files}


def consume_classroom(ws, *, stop_after_first_segment=False, max_frames=2000):
    """Use actual browser acknowledgements, never manufacture completion."""
    frames = []
    for _ in range(max_frames):
        frame = ws.receive_json()
        frames.append(frame)
        if frame.get("kind") == "segment_start":
            ws.send_json({"t": "speech_done", "seq": frame["seq"]})
            if stop_after_first_segment:
                return frames
        if frame.get("kind") == "recap":
            return frames
    pytest.fail("Classroom exceeded frame budget without natural completion")


def replay_items(client, session_id, after_seq=0, limit=1000):
    response = client.get(BASE + f"/sessions/{session_id}/replay", params={"after_seq": after_seq, "limit": limit})
    assert response.status_code == 200, response.text
    data = response.json()
    return data.get("items", data.get("events", [])), data


def test_disconnect_resumes_same_session_then_natural_completion_is_idempotent(client, teaching_settings):
    register(client)
    _, _, units = build_course(client)
    prepare(client, units[0]["id"])
    started = start_session(client, units[0]["id"])
    session_id = started["session_id"]
    with client.websocket_connect(started.get("ws_url", f"/ws/classroom/{session_id}"), headers={"Origin": ORIGIN}) as ws:
        prefix = consume_classroom(ws, stop_after_first_segment=True)
        assert any(frame["kind"] == "page" for frame in prefix)
    resumed = start_session(client, units[0]["id"])
    assert resumed["session_id"] == session_id and resumed["resumed"] is True
    assert rows(teaching_settings, "SELECT * FROM classroom_reports") == []
    with client.websocket_connect(resumed.get("ws_url", f"/ws/classroom/{session_id}"), headers={"Origin": ORIGIN}) as ws:
        actual = consume_classroom(ws)
    assert actual[-1]["kind"] == "recap"
    report = client.get(BASE + f"/sessions/{session_id}/report")
    assert report.status_code == 200, report.text
    reports = rows(teaching_settings, "SELECT * FROM classroom_reports")
    records = rows(teaching_settings, "SELECT * FROM learning_records")
    stats = rows(teaching_settings, "SELECT * FROM learning_stats")
    assert len(reports) == 1 and records and stats
    visible_records = client.get(BASE + "/me/learning-records").json()["items"]
    assert len(visible_records) == 1
    assert visible_records[0]["session_id"] == session_id
    assert visible_records[0]["unit_id"] == units[0]["id"]
    assert visible_records[0]["summary"] and isinstance(visible_records[0]["details"], dict)
    visible_stats = client.get(BASE + "/me/learning-stats").json()
    assert visible_stats["completed_units"] == 1
    assert visible_stats["elapsed_sec"] == stats[0]["study_sec"]
    jobs = rows(teaching_settings, "SELECT * FROM preparation_jobs")
    assert len(jobs) == 1 and jobs[0]["unit_id"] == units[0]["id"]
    for _ in range(2):
        assert client.get(BASE + f"/sessions/{session_id}/report").status_code == 200
        assert client.get(BASE + f"/sessions/{session_id}/recap").status_code == 200
        assert write(client, f"/sessions/{session_id}/end", {}).status_code == 200
    assert rows(teaching_settings, "SELECT * FROM classroom_reports") == reports
    assert rows(teaching_settings, "SELECT * FROM learning_records") == records
    assert rows(teaching_settings, "SELECT * FROM learning_stats") == stats
    assert start_session_conflict(client, units[0]["id"]).status_code == 409
    events, _ = replay_items(client, session_id)
    assert events
    assert all("seq" in event for event in events)
    assert [event["seq"] for event in events] == sorted({event["seq"] for event in events})
    assert rows(teaching_settings, "SELECT * FROM preparation_jobs") == jobs


def start_session_conflict(client, unit_id):
    return write(client, "/sessions", {"unit_id": unit_id})


def test_manual_end_is_unfinished_and_can_continue(client, teaching_settings):
    register(client)
    _, _, units = build_course(client)
    prepare(client, units[0]["id"])
    started = start_session(client, units[0]["id"])
    session_id = started["session_id"]
    response = write(client, f"/sessions/{session_id}/end", {})
    assert response.status_code == 200, response.text
    assert rows(teaching_settings, "SELECT * FROM classroom_reports") == []
    again = start_session(client, units[0]["id"])
    assert again["session_id"] == session_id and again["resumed"] is True
    assert len(rows(teaching_settings, "SELECT * FROM preparation_jobs")) == 1


def test_fixed_design_and_snapshot_are_guarded_by_database(client, teaching_settings):
    register(client)
    _, course, units = build_course(client)
    prepare(client, units[0]["id"])
    with closing(sqlite3.connect(teaching_settings.database_path)) as connection:
        for statement, parameters in [
            ("UPDATE unit_designs SET design_json='{}' WHERE unit_id=?", (units[0]["id"],)),
            ("UPDATE courses SET outline_json='{}' WHERE id=?", (course["id"],)),
            ("UPDATE profile_snapshots SET payload_json='{}'", ()),
        ]:
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(statement, parameters)
            connection.rollback()


def test_replay_preserves_over_500_events_and_full_text_without_new_interaction(client, teaching_settings):
    register(client)
    _, _, units = build_course(client)
    prepare(client, units[0]["id"])
    started = start_session(client, units[0]["id"])
    session_id = started["session_id"]
    with client.websocket_connect(started.get("ws_url", f"/ws/classroom/{session_id}"), headers={"Origin": ORIGIN}) as ws:
        assert consume_classroom(ws)[-1]["kind"] == "recap"
    reports = rows(teaching_settings, "SELECT * FROM classroom_reports")
    stats = rows(teaching_settings, "SELECT * FROM learning_stats")
    jobs = rows(teaching_settings, "SELECT * FROM preparation_jobs")
    assert len(reports) == 1
    long_text = "这是不能被截断的真实课堂记录。" * 30
    with closing(sqlite3.connect(teaching_settings.database_path)) as connection, connection:
        last_seq, last_offset = connection.execute(
            "SELECT COALESCE(MAX(seq),0),COALESCE(MAX(offset_ms),0) FROM classroom_events WHERE session_id=?",
            (session_id,),
        ).fetchone()
        connection.executemany(
            "INSERT INTO classroom_events(session_id,seq,offset_ms,kind,payload_json,created_at) VALUES(?,?,?,?,?,?)",
            [(session_id, last_seq + index, last_offset + index, "transcript",
              json.dumps({"speaker": "teacher", "text": long_text + str(index)}, ensure_ascii=False),
              "2026-01-01T00:00:00Z") for index in range(1, 601)],
        )
    cursor = 0
    collected = []
    for _ in range(30):
        page, _ = replay_items(client, session_id, cursor, 100)
        if not page:
            break
        collected.extend(page)
        next_cursor = page[-1]["seq"]
        assert next_cursor > cursor
        cursor = next_cursor
    else:
        pytest.fail("Replay pagination did not terminate")
    assert len(collected) == last_seq + 600
    assert [event["seq"] for event in collected] == list(range(1, last_seq + 601))
    assert long_text in json.dumps(collected, ensure_ascii=False)
    with pytest.raises(WebSocketDisconnect) as denied:
        with client.websocket_connect(started.get("ws_url", f"/ws/classroom/{session_id}"), headers={"Origin": ORIGIN}):
            pytest.fail("Completed replay must not open a new live classroom")
    assert denied.value.code == 4409
    assert rows(teaching_settings, "SELECT * FROM classroom_reports") == reports
    assert rows(teaching_settings, "SELECT * FROM learning_stats") == stats
    assert rows(teaching_settings, "SELECT * FROM preparation_jobs") == jobs


def test_websocket_rejects_untrusted_origin_and_duplicate_live_connection(client):
    register(client)
    _, _, units = build_course(client)
    prepare(client, units[0]["id"])
    started = start_session(client, units[0]["id"])
    url = started.get("ws_url", f"/ws/classroom/{started['session_id']}")
    with pytest.raises(WebSocketDisconnect) as denied:
        with client.websocket_connect(url, headers={"Origin": "https://untrusted.example"}):
            pass
    assert denied.value.code == 4403
    with client.websocket_connect(url, headers={"Origin": ORIGIN}) as ws:
        assert ws.receive_json()["kind"] == "hello"
        with pytest.raises(WebSocketDisconnect) as duplicate:
            with client.websocket_connect(url, headers={"Origin": ORIGIN}):
                pytest.fail("Second connection must not replace the active runner")
        assert duplicate.value.code == 4409


def test_other_account_cannot_read_or_start_owned_resources(client, teaching_settings):
    register(client)
    builder, course, units = build_course(client)
    prepared = prepare(client, units[0]["id"])
    started = start_session(client, units[0]["id"])
    file_urls = [prepared[name] for name in ("ppt_url", "script_url") if prepared.get(name)]
    assert len(file_urls) == 2
    for url in file_urls:
        assert client.get(url).status_code == 200
    # Real offline decks are text-only. Add an isolated media fixture beside the
    # actual parsed deck to verify the same authenticated media boundary.
    from pathlib import Path
    deck_dir = Path(rows(teaching_settings, "SELECT deck_dir FROM units WHERE id=?", (units[0]["id"],))[0]["deck_dir"])
    media_root = deck_dir / "media"
    media_root.mkdir(exist_ok=True)
    image = b'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"></svg>'
    (media_root / "test.svg").write_bytes(image)
    media_url = BASE + f"/units/{units[0]['id']}/media/test.svg"
    assert client.get(media_url).content == image
    assert client.get(BASE + f"/units/{units[0]['id']}/media/%2e%2e%2fplan.json").status_code == 404
    with TestClient(create_app(teaching_settings)) as other:
        register(other, "other-teaching@example.com")
        assert other.get(BASE + "/courses").json()["items"] == []
        assert other.get(BASE + "/me/learning-records").json()["items"] == []
        assert other.get(BASE + "/me/learning-stats").json()["completed_units"] == 0
        assert other.get(media_url).status_code == 404
        paths = [
            BUILDER + "/" + builder["id"], "/courses/" + course["id"],
            f"/units/{units[0]['id']}", f"/units/{units[0]['id']}/ppt",
            f"/sessions/{started['session_id']}", f"/sessions/{started['session_id']}/replay",
            f"/sessions/{started['session_id']}/report",
        ]
        for path in paths:
            assert other.get(BASE + path).status_code == 404, path
        for url in file_urls:
            assert other.get(url).status_code == 404, url
        assert write(other, f"/units/{units[0]['id']}/ppt", {}).status_code == 404
        assert write(other, "/sessions", {"unit_id": units[0]["id"]}).status_code == 404
        with pytest.raises(WebSocketDisconnect) as denied:
            with other.websocket_connect(started.get("ws_url", f"/ws/classroom/{started['session_id']}"), headers={"Origin": ORIGIN}):
                pass
        assert denied.value.code in {4403, 4404}
    assert rows(teaching_settings, "SELECT * FROM classroom_reports") == []


# Frozen v1 DDL: do not import SCHEMA, which is precisely what this test upgrades.
V1_SCHEMA = """
CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT);
CREATE TABLE users(id TEXT PRIMARY KEY,email TEXT NOT NULL,email_normalized TEXT NOT NULL UNIQUE,password_hash TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
CREATE TABLE auth_sessions(id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id),token_hash TEXT NOT NULL UNIQUE,created_at TEXT NOT NULL,expires_at TEXT NOT NULL,revoked_at TEXT);
CREATE TABLE student_profiles(
 user_id TEXT PRIMARY KEY REFERENCES users(id),stage TEXT,grade TEXT,stage_description TEXT,
 teaching_preferences_json TEXT NOT NULL DEFAULT '[]',presentation_preferences_json TEXT NOT NULL DEFAULT '[]',
 teaching_pace TEXT,interaction_frequency TEXT,reinforcement_preferences_json TEXT NOT NULL DEFAULT '[]',preference_notes TEXT,
 revision INTEGER NOT NULL DEFAULT 1,created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
CREATE TABLE student_subject_profiles(user_id TEXT NOT NULL REFERENCES users(id),subject TEXT NOT NULL,level TEXT,description TEXT,ability_ratings_json TEXT NOT NULL DEFAULT '{}',updated_at TEXT NOT NULL,PRIMARY KEY(user_id,subject));
INSERT INTO meta VALUES('schema_version','1');
PRAGMA user_version=1;
"""


def test_v1_upgrade_preserves_account_questionnaire_and_session(tmp_path):
    path = tmp_path / "v1.sqlite"
    user_id = "a" * 32
    raw_token = "pre-migration-session-token"
    encoded_password = hash_password(PASSWORD)
    now = "2026-01-01T00:00:00Z"
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.executescript(V1_SCHEMA)
        connection.execute("INSERT INTO users VALUES(?,?,?,?,?,?)", (user_id, "preserved@example.com", "preserved@example.com", encoded_password, now, now))
        connection.execute("INSERT INTO auth_sessions VALUES(?,?,?,?,?,?)", ("old-session", user_id, token_hash(raw_token), now, "2999-01-01T00:00:00Z", None))
        connection.execute("INSERT INTO student_profiles(user_id,stage,grade,teaching_preferences_json,teaching_pace,preference_notes,revision,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)", (user_id,"高中","高三",'["多用生活中的类比"]',"slow","迁移前的问卷",7,now,now))
        connection.execute("INSERT INTO student_subject_profiles VALUES(?,?,?,?,?,?)", (user_id,"数学","学过一些，但还不熟悉",None,'{"calculation":3}',now))
    settings = Settings(path, "migration-test-secret-at-least-32-characters", storage_path=tmp_path / "storage", teaching_offline=True)
    for _ in range(2):
        with TestClient(create_app(settings)) as migrated:
            migrated.cookies.set("mat_session", raw_token)
            assert migrated.get(BASE + "/auth/me").json()["user"]["email"] == "preserved@example.com"
            profile = migrated.get(BASE + "/me/profile").json()
            assert profile["profile_revision"] == 7 and profile["grade"] == "高三"
            assert profile["preference_notes"] == "迁移前的问卷"
            assert profile["subject_profiles"][0]["ability_ratings"] == {"calculation": 3}
            assert migrated.get(BASE + "/courses").json()["items"] == []
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 3
        assert connection.execute("SELECT password_hash FROM users").fetchone()[0] == encoded_password
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    backups = [file for file in (tmp_path / "backups").glob("*") if file.is_file()]
    assert backups, "Existing account database must be backed up before teaching migration"
    with closing(sqlite3.connect(backups[0])) as backup:
        assert backup.execute("PRAGMA user_version").fetchone()[0] == 1
        assert backup.execute("SELECT password_hash FROM users WHERE id=?", (user_id,)).fetchone()[0] == encoded_password
        assert backup.execute("SELECT revision,preference_notes FROM student_profiles WHERE user_id=?", (user_id,)).fetchone() == (7, "迁移前的问卷")
