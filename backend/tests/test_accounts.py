from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3

import pytest
from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.database import Database
from backend.app.main import create_app
from backend.app.schemas import CATALOG
from backend.app.security import SESSION_SECONDS, verify_password

BASE = "/api/v1"
ORIGIN = "http://127.0.0.1:5173"
PASSWORD = "simple-password"


@pytest.fixture
def settings(tmp_path):
    return Settings(tmp_path / "accounts.sqlite", "test-only-secret-key-at-least-32-characters")


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as value:
        yield value


def write(client, path, payload=None, method="POST", **headers):
    token = client.get(BASE + "/auth/csrf").json()["csrf_token"]
    if path == "/me/profile":
        me = client.get(BASE + "/auth/me")
        if me.status_code == 200:
            headers.setdefault("X-Expected-User", me.json()["user"]["id"])
    return client.request(method, BASE + path, json=payload, headers={"Origin": ORIGIN, "X-CSRF-Token": token, **headers})


def register(client, email="student@example.com"):
    response = write(client, "/auth/register", {"email": email, "password": PASSWORD, "password_confirm": PASSWORD})
    assert response.status_code == 201, response.text
    return response


def patch(client, **changes):
    revision = client.get(BASE + "/me/profile").json()["profile_revision"]
    return write(client, "/me/profile", {"expected_revision": revision, **changes}, "PATCH")


def test_register_auto_login_and_hashes(client, settings):
    response = register(client, " Student@EXAMPLE.com ")
    body = response.json()
    assert body["user"]["email"] == "student@example.com"
    assert body["profile_onboarding_required"] is True
    assert client.get(BASE + "/auth/me").json()["user"]["id"] == body["user"]["id"]
    session_cookie = response.headers.get_list("set-cookie")[0]
    assert "HttpOnly" in session_cookie and "SameSite=lax" in session_cookie
    assert f"Max-Age={SESSION_SECONDS}" in session_cookie
    with sqlite3.connect(settings.database_path) as db:
        password_hash = db.execute("SELECT password_hash FROM users").fetchone()[0]
        saved_token = db.execute("SELECT token_hash FROM auth_sessions").fetchone()[0]
    assert verify_password(PASSWORD, password_hash)
    assert PASSWORD not in password_hash and saved_token != client.cookies["mat_session"]
    assert "password" not in response.text and "token_hash" not in response.text


def test_duplicate_normalized_email(client):
    register(client)
    response = write(client, "/auth/register", {"email": "STUDENT@example.com", "password": PASSWORD, "password_confirm": PASSWORD})
    assert response.status_code == 409 and response.json()["code"] == "email_exists"
    assert client.get(BASE + "/auth/me").status_code == 200


@pytest.mark.parametrize("changes", [
    {"email": "not-an-email"}, {"password": "short", "password_confirm": "short"},
    {"password": "x" * 65, "password_confirm": "x" * 65},
    {"password_confirm": "other-password"}, {"email": ""},
    {"verification_code": "123456"}, {"accepted_terms": True},
])
def test_registration_validation_never_leaks_password(client, settings, changes):
    payload = {"email": "student@example.com", "password": PASSWORD, "password_confirm": PASSWORD, **changes}
    response = write(client, "/auth/register", payload)
    assert response.status_code == 422
    assert PASSWORD not in response.text and "other-password" not in response.text
    with sqlite3.connect(settings.database_path) as db:
        assert db.execute("SELECT count(*) FROM users").fetchone()[0] == 0


def test_eight_char_password_without_composition_rules(client):
    response = write(client, "/auth/register", {"email": "simple@example.com", "password": "abcdefgh", "password_confirm": "abcdefgh"})
    assert response.status_code == 201


def test_empty_questionnaire_is_valid(client):
    register(client)
    before = client.get(BASE + "/me/profile").json()
    assert before["stage"] is None and before["subject_profiles"] == []
    assert before["teaching_pace"] is None and before["reinforcement_preferences"] == []
    assert patch(client).status_code == 200


def test_full_questionnaire_and_incremental_edit(client):
    register(client)
    response = patch(client, stage="高中", grade="高一",
        teaching_preferences=["多用生活中的类比", "多解释“为什么”"],
        presentation_preferences=["相近概念放在一起对比"], teaching_pace="slow",
        interaction_frequency="key_points", reinforcement_preferences=["对比常见错误与正确做法"],
        preference_notes="公式首次出现时说明字母含义",
        subject_profiles=[{"subject": "数学", "level": "学过一些，但还不熟悉", "ability_ratings": {"calculation": 3, "abstraction": 2}},
                          {"subject": "物理", "ability_ratings": {"modeling": 1, "concepts": "uncertain", "experimental_evidence": "not_studied"}},
                          {"subject": "编程", "description": "学习过 Python"}])
    assert response.status_code == 200, response.text
    saved = response.json()
    assert saved["profile_revision"] == 2 and len(saved["subject_profiles"]) == 3
    response = patch(client, subject_profiles=[{"subject": "数学", "ability_ratings": {"calculation": 5}}])
    values = response.json()
    assert values["subject_profiles"][0]["ability_ratings"] == {"calculation": 5, "abstraction": 2}
    assert values["teaching_pace"] == "slow" and len(values["subject_profiles"]) == 3
    assert values["preference_notes"] == "公式首次出现时说明字母含义"


def test_all_nine_subjects_and_five_levels(client):
    register(client)
    subjects = [{"subject": subject, "ability_ratings": {code: (index % 5) + 1 for index, code in enumerate(codes)}} for subject, codes in CATALOG["abilities"].items()]
    response = patch(client, subject_profiles=subjects)
    assert response.status_code == 200
    assert sum(len(item["ability_ratings"]) for item in response.json()["subject_profiles"]) == 46


@pytest.mark.parametrize("value", [0, 6, 1.5, True, "3", "bad"])
def test_invalid_ability_levels_rejected_atomically(client, value):
    register(client)
    response = patch(client, stage="高中", subject_profiles=[{"subject": "数学", "ability_ratings": {"calculation": value}}])
    assert response.status_code == 422
    saved = client.get(BASE + "/me/profile").json()
    assert saved["profile_revision"] == 1 and saved["stage"] is None


@pytest.mark.parametrize("change", [
    {"subject_profiles": [{"subject": "物理", "ability_ratings": {"calculation": 3}}]},
    {"subject_profiles": [{"subject": "编程", "ability_ratings": {"modeling": 3}}]},
    {"subject_profiles": [{"subject": "数学"}, {"subject": "数学"}]},
    {"subject_profiles": [{"subject": "数学"}], "removed_subjects": ["数学"]},
    {"subject_profiles": None}, {"teaching_preferences": None},
    {"teaching_preferences": ["unknown"]}, {"teaching_pace": "fast"},
    {"interaction_frequency": "never"}, {"preference_notes": "字" * 301},
    {"learning_stats": {"mastery": 100}}, {"user_id": "another-user"},
])
def test_invalid_profile_fields_rejected(client, change):
    register(client)
    assert patch(client, **change).status_code == 422


def test_clear_and_remove_preserve_other_fields(client):
    register(client)
    patch(client, teaching_pace="compact", reinforcement_preferences=["用几句话总结"], preference_notes="示例",
          subject_profiles=[{"subject": "数学", "ability_ratings": {"calculation": 4, "abstraction": 2}}, {"subject": "物理"}])
    response = patch(client, teaching_pace=None, reinforcement_preferences=[], preference_notes=None,
                     subject_profiles=[{"subject": "数学", "ability_ratings": {"calculation": None}}], removed_subjects=["物理"])
    saved = response.json()
    assert saved["teaching_pace"] is None and saved["reinforcement_preferences"] == []
    assert saved["preference_notes"] is None and len(saved["subject_profiles"]) == 1
    assert saved["subject_profiles"][0]["ability_ratings"] == {"calculation": None, "abstraction": 2}


def test_stage_grade_validation_and_hidden_field_cleanup(client):
    register(client)
    assert patch(client, stage="高中", grade="初二").status_code == 422
    assert patch(client, stage="其他", stage_description="毕业后自学").status_code == 200
    saved = patch(client, stage="高中", grade="高二").json()
    assert saved["stage_description"] is None and saved["grade"] == "高二"
    assert patch(client, stage="大学").json()["grade"] is None


def test_conflicting_edits_do_not_overwrite(client):
    register(client)
    assert patch(client, stage="高中").status_code == 200
    response = write(client, "/me/profile", {"expected_revision": 1, "stage": "大学"}, "PATCH")
    assert response.status_code == 409 and response.json()["code"] == "stale_revision"
    assert client.get(BASE + "/me/profile").json()["stage"] == "高中"


def test_wrong_password_and_unknown_email_are_indistinguishable(client):
    register(client)
    responses = [write(client, "/auth/login", {"email": email, "password": "wrong-password"}) for email in ["student@example.com", "missing@example.com"]]
    assert [value.status_code for value in responses] == [401, 401]
    assert responses[0].json() == responses[1].json()


def test_login_logout_and_expiry(client, settings):
    register(client)
    patch(client, stage="高中")
    old_cookie = client.cookies["mat_session"]
    assert write(client, "/auth/logout", {}).status_code == 204
    assert client.get(BASE + "/auth/me").status_code == 401
    assert write(client, "/auth/logout", {}).status_code == 204
    response = write(client, "/auth/login", {"email": "student@example.com", "password": PASSWORD})
    assert response.status_code == 200 and client.cookies["mat_session"] != old_cookie
    assert client.get(BASE + "/me/profile").json()["stage"] == "高中"
    assert client.get(BASE + "/auth/me", headers={"Cookie": "mat_session=" + old_cookie}).status_code == 401
    with sqlite3.connect(settings.database_path) as db:
        created, expires = db.execute("SELECT created_at,expires_at FROM auth_sessions WHERE revoked_at IS NULL").fetchone()
        assert datetime.fromisoformat(expires) - datetime.fromisoformat(created) == timedelta(days=7)
        db.execute("UPDATE auth_sessions SET expires_at='2000-01-01T00:00:00Z'")
    assert client.get(BASE + "/auth/me").status_code == 401


def test_csrf_origin_and_session_binding(client):
    payload = {"email": "student@example.com", "password": PASSWORD, "password_confirm": PASSWORD}
    assert client.post(BASE + "/auth/register", json=payload).status_code == 403
    token = client.get(BASE + "/auth/csrf").json()["csrf_token"]
    assert client.post(BASE + "/auth/register", json=payload, headers={"Origin": "https://evil.example", "X-CSRF-Token": token}).status_code == 403
    assert client.post(BASE + "/auth/register", json=payload, headers={"Origin": ORIGIN, "X-CSRF-Token": token + "x"}).status_code == 403
    register(client)
    # The anonymous token must not work after the session has rotated.
    response = client.patch(BASE + "/me/profile", json={"expected_revision": 1}, headers={"Origin": ORIGIN, "Cookie": f"mat_csrf={token}; mat_session={client.cookies['mat_session']}", "X-CSRF-Token": token})
    assert response.status_code == 403


def test_account_isolation_and_cookie_switch_guard(client, settings):
    a = register(client).json()["user"]["id"]
    patch(client, stage="高中", preference_notes="A 的资料")
    with TestClient(create_app(settings)) as other:
        b = register(other, "other@example.com").json()["user"]["id"]
        assert a != b
        assert other.get(BASE + "/me/profile").json()["stage"] is None
        switched = write(other, "/me/profile", {"expected_revision": 1, "stage": "大学"}, "PATCH", **{"X-Expected-User": a})
        assert switched.status_code == 409 and switched.json()["code"] == "account_changed"
        assert patch(other, stage="大学").status_code == 200
        assert client.get(BASE + "/me/profile").json()["preference_notes"] == "A 的资料"


def test_unauthenticated_and_restart_persistence(client, settings):
    assert client.get(BASE + "/me/profile").status_code == 401
    register(client)
    patch(client, stage="高中", grade="高三")
    raw = client.cookies["mat_session"]
    with TestClient(create_app(settings)) as restarted:
        restarted.cookies.set("mat_session", raw)
        assert restarted.get(BASE + "/auth/me").status_code == 200
        assert restarted.get(BASE + "/me/profile").json()["grade"] == "高三"


def test_concurrent_revision_updates_have_only_one_winner(client, settings):
    user_id = register(client).json()["user"]["id"]
    from backend.app.schemas import ProfilePatch
    from backend.app.services import update_profile
    from backend.app.errors import ApiError

    def update(stage):
        try:
            update_profile(Database(settings.database_path), user_id, ProfilePatch(expected_revision=1, stage=stage))
            return 200
        except ApiError as error:
            return error.status
    with ThreadPoolExecutor(max_workers=2) as executor:
        assert sorted(executor.map(update, ["高中", "大学"])) == [200, 409]


def test_secure_cookie_configuration(settings):
    secure = Settings(settings.database_path, settings.secret_key, cookie_secure=True)
    with TestClient(create_app(secure), base_url="https://testserver") as client:
        response = register(client)
        assert all("Secure" in value for value in response.headers.get_list("set-cookie"))


def test_rate_limit(client):
    for _ in range(30):
        assert write(client, "/auth/login", {"email": "missing@example.com", "password": PASSWORD}).status_code == 401
    assert write(client, "/auth/login", {"email": "missing@example.com", "password": PASSWORD}).status_code == 429


def test_existing_legacy_database_is_not_modified(tmp_path):
    path = tmp_path / "legacy.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE classroom_data (content TEXT)")
        db.execute("INSERT INTO classroom_data VALUES ('keep')")
    with pytest.raises(RuntimeError, match="existing non-account database"):
        Database(path).initialize()
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT content FROM classroom_data").fetchone()[0] == "keep"
        assert db.execute("SELECT name FROM sqlite_master WHERE name='users'").fetchone() is None
