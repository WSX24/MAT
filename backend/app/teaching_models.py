"""Persisted teaching entities; fixed designs and generation snapshots are immutable."""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Course:
    id: str
    owner_user_id: str
    title: str
    outline: dict
    locked_at: str


@dataclass(frozen=True)
class CourseUnit:
    id: str
    course_id: str
    title: str
    order_index: int
    knowledge_points: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class UnitDesign:
    unit_id: str
    design: dict
    content_hash: str


@dataclass(frozen=True)
class ProfileSnapshot:
    id: str
    owner_user_id: str
    unit_id: str
    profile_revision: int
    payload: dict
    created_at: str


@dataclass(frozen=True)
class PreparationJob:
    id: str
    unit_id: str
    snapshot_id: str
    ppt_status: str
    script_status: str


@dataclass(frozen=True)
class ClassroomSession:
    id: str
    owner_user_id: str
    unit_id: str
    status: str
    completion_reason: str | None = None


@dataclass(frozen=True)
class ClassroomEvent:
    session_id: str
    seq: int
    offset_ms: int
    kind: str
    payload: dict


@dataclass(frozen=True)
class ClassroomReport:
    session_id: str
    owner_user_id: str
    report: dict


@dataclass(frozen=True)
class LearningRecord:
    id: str
    owner_user_id: str
    session_id: str
    knowledge_points: list[str]
    details: dict


@dataclass(frozen=True)
class Artifact:
    id: str
    owner_user_id: str
    unit_id: str
    job_id: str
    kind: str
    path: str


@dataclass(frozen=True)
class LearningStats:
    owner_user_id: str
    completed_lessons: int = 0
    study_sec: float = 0
    qa_count: int = 0
    reexplain_count: int = 0


@dataclass(frozen=True)
class LearningSummary:
    owner_user_id: str
    subject: str
    summary_text: str
    sources: list[str] = field(default_factory=list)
