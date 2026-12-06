"""Persisted business entities; JSON fields are decoded by the service layer."""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class User:
    id: str
    email: str
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class AuthSession:
    id: str
    user_id: str
    token_hash: str
    created_at: str
    expires_at: str
    revoked_at: str | None = None


@dataclass
class StudentSubjectProfile:
    subject: str
    level: str | None = None
    description: str | None = None
    ability_ratings: dict[str, int | str | None] = field(default_factory=dict)
    updated_at: str | None = None


@dataclass
class StudentProfile:
    user_id: str = ""
    stage: str | None = None
    grade: str | None = None
    stage_description: str | None = None
    teaching_preferences: list[str] = field(default_factory=list)
    presentation_preferences: list[str] = field(default_factory=list)
    teaching_pace: str | None = None
    interaction_frequency: str | None = None
    reinforcement_preferences: list[str] = field(default_factory=list)
    preference_notes: str | None = None
    subject_profiles: list[StudentSubjectProfile] = field(default_factory=list)
    profile_revision: int = 1
    updated_at: str | None = None
