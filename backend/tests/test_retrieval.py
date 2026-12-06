"""Durable retrieval boundaries with actual SQLite and deterministic test vectors.

These exercise isolation/recovery, not the quality of the real BGE model. The
separate real-model evaluation must demonstrate semantic recall.
"""
from __future__ import annotations

import asyncio
from dataclasses import replace
import json
import math
import time

import pytest

from backend.app.config import Settings
from backend.app.database import Database
from backend.app.retrieval.service import LearningRetrieval
from backend.app.retrieval.index import ChromaIndex
from backend.app.retrieval.embeddings import LocalEncoder


NOW = "2026-01-01T00:00:00Z"


class CharacterTokenizer:
    def encode(self, text, add_special_tokens=False):
        return [ord(char) for char in text]

    def decode(self, tokens, **kwargs):
        return "".join(chr(token) for token in tokens)


class TestEncoder:
    __test__ = False
    tokenizer = CharacterTokenizer()

    def encode_texts(self, texts, query=False):
        result = []
        for text in texts:
            vector = [float(any(word in text for word in words)) for words in (
                ("氯", "卤素", "氧化性"), ("酯化", "有机物"), ("积分", "微分"),
            )]
            result.append(vector if any(vector) else [0.1, 0.1, 0.1])
        return result


class MemoryIndex:
    def __init__(self):
        self.values = {}
        self.fail = False
        self.delay = 0
        self.override = None
        self.queries = []

    def upsert(self, chunks, embeddings):
        if self.fail:
            raise RuntimeError("injected index write failure")
        for chunk, vector in zip(chunks, embeddings):
            self.values[chunk["id"]] = (dict(chunk), vector)

    def contains(self, ids):
        return all(key in self.values for key in ids)

    def query(self, vector, owner, subject, limit, record_ids=None):
        self.queries.append((owner, subject, record_ids))
        if self.delay:
            time.sleep(self.delay)
        if self.override is not None:
            return self.override
        result = []
        for key, (chunk, embedding) in self.values.items():
            if chunk["owner_user_id"] != owner:
                continue
            if record_ids is not None and chunk["record_id"] not in record_ids:
                continue
            if chunk.get("subject", subject) != subject:
                continue
            dot = sum(a * b for a, b in zip(vector, embedding))
            norm = math.sqrt(sum(a * a for a in vector) * sum(b * b for b in embedding))
            result.append({"id": key, "distance": 1 - dot / norm})
        return sorted(result, key=lambda item: item["distance"])[:limit]


@pytest.fixture
def retrieval(tmp_path):
    settings = Settings(
        database_path=tmp_path / "mat.sqlite",
        secret_key="retrieval-tests-use-isolated-data-at-least-32-characters",
        storage_path=tmp_path / "storage",
        retrieval_enabled=True,
    )
    db = Database(settings.database_path)
    db.initialize()
    index = MemoryIndex()
    service = LearningRetrieval(db, settings, encoder=TestEncoder(), index=index)
    yield service, db, index, settings
    asyncio.run(service.shutdown())


def seed(db, record_id, owner="owner", *, knowledge="次氯酸的性质", text="次氯酸具有氧化性和漂白性。", subject="化学"):
    with db.connect() as connection, connection:
        connection.execute("INSERT OR IGNORE INTO users VALUES(?,?,?,?,?,?)", (owner, owner + "@example.com", owner + "@example.com", "unused-test-hash", NOW, NOW))
        course, unit, session = "course-" + record_id, "unit-" + record_id, "session-" + record_id
        connection.execute("INSERT INTO courses(id,owner_user_id,title,subject,outline_json,locked_at,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)", (course, owner, "课程" + record_id, subject, "{}", NOW, NOW, NOW))
        connection.execute("INSERT INTO units(id,course_id,title,order_index,plan_unit_id,knowledge_json) VALUES(?,?,?,?,?,?)", (unit, course, knowledge, 1, unit, json.dumps([knowledge])))
        connection.execute("INSERT INTO sessions(id,owner_user_id,unit_id,profile_id,status,started_at,completion_reason) VALUES(?,?,?,?,'ended',?,'natural_completion')", (session, owner, unit, owner, NOW))
        report = {"completed": True, "knowledge_points": [knowledge], "transcript": [{"text": text, "speaker": "teacher"}], "topics": [knowledge]}
        connection.execute("INSERT INTO classroom_reports VALUES(?,?,?,?,?)", (session, owner, unit, json.dumps(report, ensure_ascii=False), NOW))
        details = {"summary": "已完成实际课堂", "elapsed_sec": 180, "qa_count": 0, "qa_pairs": [], "topics": [knowledge]}
        connection.execute("INSERT INTO learning_records VALUES(?,?,?,?,?,?,?,?)", (record_id, owner, course, unit, session, json.dumps([knowledge], ensure_ascii=False), json.dumps(details, ensure_ascii=False), NOW))
    return session


def capture(service, db, owner="owner", subject="化学"):
    with db.connect() as connection:
        return service.capture(connection, owner, subject)


def table(db, name):
    assert name in {"learning_index_jobs", "learning_chunks", "classroom_reports", "learning_records"}
    with db.connect() as connection:
        return [dict(row) for row in connection.execute("SELECT * FROM " + name)]


def test_indexing_is_idempotent_and_persists_real_source_chunks(retrieval):
    service, db, index, _ = retrieval
    seed(db, "history")
    sources = capture(service, db)
    service.backfill_sync(sources)
    first_chunks = table(db, "learning_chunks")
    assert first_chunks
    assert all(chunk["record_id"] == "history" for chunk in first_chunks)
    assert any("氧化性和漂白性" in chunk["text"] for chunk in first_chunks)
    assert table(db, "learning_index_jobs")[0]["status"] == "ready"
    service.backfill_sync(sources)
    assert table(db, "learning_chunks") == first_chunks
    assert len(table(db, "learning_index_jobs")) == 1
    assert len(index.values) == len(first_chunks)


def test_semantic_candidate_is_not_discarded_by_exact_knowledge_name(retrieval):
    service, db, _, _ = retrieval
    seed(db, "chlorine", knowledge="次氯酸的性质")
    seed(db, "organic", knowledge="酯化反应", text="有机物的酯化反应需要催化剂。")
    selected = service.select_sync(capture(service, db), ["氯气与碱的反应，次氯酸的性质：弱酸性、强氧化性、漂白性"])
    assert [record["id"] for record in selected.records] == ["chlorine"]
    assert selected.records[0]["matched_excerpts"]
    assert any("次氯酸" in chunk["text"] for chunk in selected.records[0]["matched_excerpts"])
    assert all("distance" in chunk for chunk in selected.records[0]["matched_excerpts"])


def test_tampered_index_cannot_cross_owner_or_frozen_record_boundary(retrieval):
    service, db, index, _ = retrieval
    seed(db, "allowed")
    seed(db, "foreign", "another-user")
    frozen = capture(service, db)
    # All dates deliberately identical: timestamp-only filtering would admit it.
    seed(db, "later")
    with db.connect() as connection:
        everything = service.capture(connection, "owner", "化学") + service.capture(connection, "another-user", "化学")
    service.backfill_sync(everything)
    index.override = [{"id": chunk["id"], "distance": 0.01} for chunk in table(db, "learning_chunks")]
    selected = service.select_sync(frozen, ["次氯酸的氧化性"])
    assert {record["id"] for record in selected.records} == {"allowed"}
    assert all(chunk["id"] in {row["id"] for row in table(db, "learning_chunks") if row["record_id"] == "allowed"} for record in selected.records for chunk in record["matched_excerpts"])


def test_sqlite_revalidation_rejects_index_for_no_longer_completed_source(retrieval):
    service, db, index, _ = retrieval
    session = seed(db, "revoked")
    frozen = capture(service, db)
    service.backfill_sync(frozen)
    index.override = [{"id": chunk["id"], "distance": 0.01} for chunk in table(db, "learning_chunks")]
    with db.connect() as connection, connection:
        connection.execute("UPDATE sessions SET completion_reason=NULL,status='paused' WHERE id=?", (session,))
    selected = service.select_sync(frozen, ["次氯酸的氧化性"])
    assert selected.records == []


def test_index_write_failure_can_retry_without_losing_report_or_duplicate_chunks(retrieval):
    service, db, index, _ = retrieval
    seed(db, "retry")
    sources = capture(service, db)
    index.fail = True
    service.backfill_sync(sources)
    assert table(db, "learning_index_jobs")[0]["status"] == "failed"
    assert len(table(db, "classroom_reports")) == len(table(db, "learning_records")) == 1
    index.fail = False
    service.backfill_sync(sources, retry_failed=True)
    jobs = table(db, "learning_index_jobs")
    assert len(jobs) == 1 and jobs[0]["status"] == "ready"
    assert len(index.values) == len(table(db, "learning_chunks"))


def test_ready_sql_job_repairs_missing_vector_without_creating_new_job(retrieval):
    service, db, index, _ = retrieval
    seed(db, "repair")
    sources = capture(service, db)
    service.backfill_sync(sources)
    job_id = table(db, "learning_index_jobs")[0]["id"]
    missing = next(iter(index.values))
    del index.values[missing]
    service.backfill_sync(sources)
    assert missing in index.values
    assert [job["id"] for job in table(db, "learning_index_jobs")] == [job_id]
    assert len(index.values) == len(table(db, "learning_chunks"))


def test_inconsistent_unit_reference_cannot_expose_another_students_content(retrieval):
    service, db, _, _ = retrieval
    seed(db, "owned")
    seed(db, "foreign", "another-user")
    # FK validity alone is not enough: an imported row could point at an existing
    # foreign unit while its session/course/owner fields still claim ownership.
    with db.connect() as connection, connection:
        connection.execute("UPDATE learning_records SET unit_id='unit-foreign' WHERE id='owned'")
    assert capture(service, db) == []


def test_query_timeout_returns_explicit_fallback_without_blocking_event_loop(retrieval):
    service, db, index, settings = retrieval
    seed(db, "timeout")
    sources = capture(service, db)
    service.backfill_sync(sources)
    slow = LearningRetrieval(db, replace(settings, retrieval_timeout_sec=0.03), encoder=TestEncoder(), index=index)
    index.delay = 0.25

    async def run():
        beats = 0
        async def heartbeat():
            nonlocal beats
            for _ in range(5):
                await asyncio.sleep(0.005)
                beats += 1
        selected, _ = await asyncio.gather(slow.select(sources, ["次氯酸的氧化性"]), heartbeat())
        assert beats == 5
        assert "timeout" in json.dumps(selected.trace).lower()
        await slow.shutdown()
        return selected

    before = time.monotonic()
    selected = asyncio.run(run())
    assert time.monotonic() - before < 2
    assert isinstance(selected.records, list)


def test_actual_chroma_persists_and_filters_owner_subject_and_allowed_records(tmp_path):
    pytest.importorskip("chromadb")
    path = tmp_path / "vectors"
    first = ChromaIndex(path, "test-persistence")
    chunks = [
        {"id": key, "owner_user_id": owner, "subject": subject, "record_id": record, "index_job_id": "job-" + key, "text": "真实来源 " + key}
        for key, owner, subject, record in [
            ("allowed", "owner", "化学", "record-1"),
            ("later", "owner", "化学", "record-2"),
            ("foreign", "other", "化学", "record-3"),
            ("math", "owner", "数学", "record-4"),
        ]
    ]
    try:
        first.upsert(chunks, [[1.0, 0.0]] * len(chunks))
        result = first.query([1.0, 0.0], "owner", "化学", 10, ["record-1"])
        assert [item["id"] for item in result] == ["allowed"]
        assert result[0]["distance"] == pytest.approx(0, abs=1e-6)
        assert first.contains(["allowed"])
        assert not first.contains(["allowed", "missing"])
        assert first.query([1.0, 0.0], "owner", "化学", 10, []) == []
    finally:
        first.close()
    reopened = ChromaIndex(path, "test-persistence")
    try:
        assert {item["id"] for item in reopened.query([1.0, 0.0], "owner", "化学", 10)} == {"allowed", "later"}
    finally:
        reopened.close()


def test_actual_chroma_rejects_second_writer_until_first_releases_lock(tmp_path):
    pytest.importorskip("chromadb")
    first = ChromaIndex(tmp_path / "vectors", "test-lock")
    second = ChromaIndex(tmp_path / "vectors", "test-lock")
    try:
        first.collection()
        with pytest.raises(RuntimeError, match="vector_index_in_use"):
            second.collection()
    finally:
        second.close()
        first.close()
    try:
        assert second.collection().count() == 0
    finally:
        second.close()


def test_local_model_manifest_must_match_indexed_model_revision(tmp_path):
    model = tmp_path / "model"
    model.mkdir()
    (model / "config.json").write_text("{}", encoding="utf-8")
    settings = Settings(tmp_path / "unused.sqlite", "manifest-test-secret-at-least-32-characters", retrieval_model_path=model)
    encoder = LocalEncoder(settings)
    with pytest.raises(RuntimeError, match="manifest_missing"):
        encoder.load()
    (model / "mat-model.json").write_text(json.dumps({"model": settings.retrieval_model, "revision": "different-revision"}), encoding="utf-8")
    with pytest.raises(RuntimeError, match="revision_mismatch"):
        encoder.load()


def test_background_recovery_retires_superseded_pending_source(retrieval):
    service, db, _, _ = retrieval
    seed(db,"history")
    original = capture(service,db)[0]
    with db.connect() as connection,connection:
        old_job = service.enqueue(connection,original)
        connection.execute("UPDATE learning_records SET details_json=? WHERE id='history'",(json.dumps({"summary":"校正后的实际课堂资料"}),))
    service._background()
    jobs = {job["id"]:job for job in table(db,"learning_index_jobs")}
    assert jobs[old_job]["status"] == "failed"
    assert jobs[old_job]["last_error"] == "source_changed"
    assert any(job["status"] == "ready" for key,job in jobs.items() if key != old_job)
