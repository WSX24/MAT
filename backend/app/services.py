from dataclasses import asdict
import json
import secrets
import sqlite3
from uuid import uuid4

from .database import Database
from .errors import ApiError
from .models import AuthSession, StudentProfile, StudentSubjectProfile, User
from .schemas import CATALOG, ProfilePatch
from .security import DUMMY_PASSWORD_HASH, hash_password, session_expiry, token_hash, utc_now, verify_password

JSON_FIELDS = ("teaching_preferences", "presentation_preferences", "reinforcement_preferences")
SCALAR_FIELDS = ("stage", "grade", "stage_description", "teaching_pace", "interaction_frequency", "preference_notes")


def new_session(connection, user_id: str) -> tuple[AuthSession, str]:
    raw = secrets.token_urlsafe(48)
    created_at = utc_now()
    session = AuthSession(uuid4().hex, user_id, token_hash(raw), created_at, session_expiry(created_at))
    connection.execute(
        "INSERT INTO auth_sessions(id,user_id,token_hash,created_at,expires_at) VALUES (?,?,?,?,?)",
        (session.id, session.user_id, session.token_hash, session.created_at, session.expires_at),
    )
    return session, raw


def revoke(connection, raw_token: str):
    connection.execute("UPDATE auth_sessions SET revoked_at=? WHERE token_hash=? AND revoked_at IS NULL", (utc_now(), token_hash(raw_token)))


def register(db: Database, email: str, password: str, old_token: str):
    now = utc_now()
    user = User(uuid4().hex, email, now, now)
    password_hash = hash_password(password)
    try:
        with db.connect() as connection, connection:
            connection.execute("INSERT INTO users VALUES (?,?,?,?,?,?)", (user.id, user.email, email, password_hash, now, now))
            connection.execute("INSERT INTO student_profiles(user_id,created_at,updated_at) VALUES (?,?,?)", (user.id, now, now))
            session, raw = new_session(connection, user.id)
            revoke(connection, old_token)
    except sqlite3.IntegrityError:
        raise ApiError(409, "email_exists", "该邮箱已注册，请直接登录", {"email": ["该邮箱已注册"]}) from None
    return user, session, raw


def login(db: Database, email: str, password: str, old_token: str):
    with db.connect() as connection:
        row = connection.execute("SELECT * FROM users WHERE email_normalized=?", (email,)).fetchone()
    correct = verify_password(password, row["password_hash"] if row else DUMMY_PASSWORD_HASH)
    if not correct or row is None:
        raise ApiError(401, "invalid_credentials", "邮箱或密码不正确")
    user = User(row["id"], row["email"], row["created_at"], row["updated_at"])
    with db.connect() as connection, connection:
        session, raw = new_session(connection, user.id)
        revoke(connection, old_token)
    return user, session, raw


def authenticate(db: Database, raw: str) -> tuple[User, AuthSession]:
    with db.connect() as connection:
        row = connection.execute(
            """SELECT u.*,s.id AS session_id,s.token_hash,s.created_at AS session_created_at,s.expires_at,s.revoked_at
            FROM auth_sessions s JOIN users u ON u.id=s.user_id
            WHERE s.token_hash=? AND s.revoked_at IS NULL AND s.expires_at>?""", (token_hash(raw), utc_now()),
        ).fetchone()
    if row is None:
        raise ApiError(401, "unauthenticated", "登录状态已失效，请重新登录")
    return (
        User(row["id"], row["email"], row["created_at"], row["updated_at"]),
        AuthSession(row["session_id"], row["id"], row["token_hash"], row["session_created_at"], row["expires_at"], row["revoked_at"]),
    )


def read_profile(connection, user_id: str) -> StudentProfile:
    row = connection.execute("SELECT * FROM student_profiles WHERE user_id=?", (user_id,)).fetchone()
    subjects = [StudentSubjectProfile(
        subject=item["subject"], level=item["level"], description=item["description"],
        ability_ratings=json.loads(item["ability_ratings_json"]), updated_at=item["updated_at"],
    ) for item in connection.execute("SELECT * FROM student_subject_profiles WHERE user_id=? ORDER BY rowid", (user_id,))]
    return StudentProfile(
        user_id=user_id,
        **{name: row[name] for name in SCALAR_FIELDS},
        **{name: json.loads(row[name + "_json"]) for name in JSON_FIELDS},
        subject_profiles=subjects, profile_revision=row["revision"], updated_at=row["updated_at"],
    )


def get_profile(db: Database, user_id: str) -> dict:
    with db.connect() as connection:
        connection.execute("BEGIN")
        return asdict(read_profile(connection, user_id))


def update_profile(db: Database, user_id: str, patch: ProfilePatch) -> dict:
    with db.connect() as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        profile = read_profile(connection, user_id)
        if profile.profile_revision != patch.expected_revision:
            raise ApiError(409, "stale_revision", "资料已在其他页面更新，请重新载入后再保存")
        old_stage = profile.stage
        fields = patch.model_fields_set
        for name in SCALAR_FIELDS + JSON_FIELDS:
            if name in fields:
                value = getattr(patch, name)
                setattr(profile, name, value.strip() or None if isinstance(value, str) else value)
        if old_stage != profile.stage and "grade" not in fields:
            profile.grade = None
        if profile.stage != "其他":
            profile.stage_description = None
        if profile.grade and profile.grade not in CATALOG["grades"].get(profile.stage, []):
            raise ApiError(422, "invalid", "年级与学段不匹配", {"grade": ["请选择当前学段的年级"]})
        now = utc_now()
        parameters = [getattr(profile, name) for name in SCALAR_FIELDS]
        parameters += [json.dumps(getattr(profile, name), ensure_ascii=False) for name in JSON_FIELDS]
        assignments = [name + "=?" for name in SCALAR_FIELDS] + [name + "_json=?" for name in JSON_FIELDS]
        connection.execute(
            "UPDATE student_profiles SET " + ",".join(assignments) + ",revision=revision+1,updated_at=? WHERE user_id=?",
            (*parameters, now, user_id),
        )
        existing = {subject.subject: subject for subject in profile.subject_profiles}
        if len((existing.keys() | {item.subject for item in patch.subject_profiles or []}) - set(patch.removed_subjects)) > 30:
            raise ApiError(422, "invalid", "最多保存 30 个科目的资料")
        for subject in patch.removed_subjects:
            connection.execute("DELETE FROM student_subject_profiles WHERE user_id=? AND subject=?", (user_id, subject))
        for item in patch.subject_profiles or []:
            saved = existing.get(item.subject, StudentSubjectProfile(subject=item.subject))
            for name in ("level", "description"):
                if name in item.model_fields_set:
                    value = getattr(item, name)
                    setattr(saved, name, value.strip() or None if isinstance(value, str) else value)
            if item.ability_ratings is not None:
                saved.ability_ratings.update(item.ability_ratings)
            connection.execute(
                """INSERT INTO student_subject_profiles(user_id,subject,level,description,ability_ratings_json,updated_at)
                VALUES (?,?,?,?,?,?) ON CONFLICT(user_id,subject) DO UPDATE SET
                level=excluded.level,description=excluded.description,ability_ratings_json=excluded.ability_ratings_json,updated_at=excluded.updated_at""",
                (user_id, item.subject, saved.level, saved.description, json.dumps(saved.ability_ratings, ensure_ascii=False), now),
            )
        return asdict(read_profile(connection, user_id))
