"""Durable indexing and bounded retrieval, isolated from classroom/model loops."""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import hashlib
import json
import logging
import threading

from ..security import utc_now
from .chunks import build_chunks, normalize_subject, source_hash
from .embeddings import LocalEncoder
from .index import ChromaIndex

log = logging.getLogger(__name__)


def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def parsed(value, default):
    try:
        return json.loads(value) if isinstance(value, str) else value or default
    except (ValueError, TypeError):
        return default


def failure_reason(error):
    code = str(error).split(":",1)[0]
    known = {"embedding_unavailable","embedding_model_manifest_missing","embedding_model_revision_mismatch",
             "vector_index_in_use","index_error","source_changed","retrieval_closed"}
    return code if code in known else "embedding_or_index_error"


@dataclass
class Selection:
    records: list[dict]
    trace: dict


class LearningRetrieval:
    def __init__(self, database, settings, encoder=None, index=None):
        self.database, self.settings = database, settings
        signature = {"model": settings.retrieval_model, "revision": settings.retrieval_revision,
                     "chunker": "classroom-v1-t320", "normalized": True, "distance": "cosine"}
        self.index_version = hashlib.sha256(dump(signature).encode()).hexdigest()[:24]
        self.encoder = encoder or LocalEncoder(settings)
        self.index = index or ChromaIndex(settings.retrieval_path or settings.storage_root / "vector_index", self.index_version)
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mat-learning-index")
        self.closed = threading.Event()
        self.serial = threading.RLock()
        self.worker = None
        self.last_error = None
        self.discovered = False

    def capture(self, connection, owner=None, subject=None, record_id=None):
        sql = """SELECT r.*,u.title,c.subject,p.report_json FROM learning_records r
            JOIN units u ON u.id=r.unit_id JOIN courses c ON c.id=r.course_id
            JOIN sessions s ON s.id=r.session_id
            LEFT JOIN classroom_reports p ON p.session_id=r.session_id
                AND p.owner_user_id=r.owner_user_id AND p.unit_id=r.unit_id
            WHERE r.owner_user_id=c.owner_user_id AND s.owner_user_id=r.owner_user_id
            AND u.course_id=r.course_id AND s.unit_id=r.unit_id
            AND s.completion_reason='natural_completion'"""
        params = []
        if owner is not None:
            sql += " AND r.owner_user_id=?"; params.append(owner)
        if record_id is not None:
            sql += " AND r.id=?"; params.append(record_id)
        sql += " ORDER BY r.created_at DESC,r.id DESC"
        result = []
        for row in connection.execute(sql, params).fetchall():
            source = dict(row)
            source["subject"] = normalize_subject(source["subject"] or "")
            if subject is not None and source["subject"] != normalize_subject(subject):
                continue
            source["events"] = []
            for event in connection.execute("SELECT seq,kind,payload_json FROM classroom_events WHERE session_id=? AND kind IN ('transcript','student_input','segment_start') ORDER BY seq", (source["session_id"],)):
                frame = parsed(event["payload_json"], {})
                if isinstance(frame, dict):
                    source["events"].append(dict(frame, seq=event["seq"], kind=event["kind"]))
            result.append(source)
        return result

    def enqueue(self, connection, source):
        digest = source_hash(source)
        key = "ix-" + hashlib.sha256((source["id"] + digest + self.index_version).encode()).hexdigest()[:32]
        now = utc_now()
        connection.execute("""INSERT OR IGNORE INTO learning_index_jobs
            (id,owner_user_id,record_id,source_hash,index_version,status,attempts,created_at,updated_at)
            VALUES (?,?,?,?,?,'pending',0,?,?)""",
            (key, source["owner_user_id"], source["id"], digest, self.index_version, now, now))
        return key

    def enqueue_record(self, connection, owner, record_id):
        if self.settings.retrieval_enabled:
            for source in self.capture(connection, owner, record_id=record_id):
                self.enqueue(connection, source)

    def _resources(self):
        if self.closed.is_set():
            raise RuntimeError("retrieval_closed")
        # Process lock is taken before any indexing state changes.
        if hasattr(self.index, "collection"):
            self.index.collection()
        self.encoder.tokenizer

    def _current(self, connection, source):
        rows = self.capture(connection, source["owner_user_id"], record_id=source["id"])
        return bool(rows and source_hash(rows[0]) == source_hash(source))

    def _index_source(self, source, retry_failed=False):
        with self.database.connect() as connection, connection:
            if not self._current(connection, source):
                return "skipped"
            job_id = self.enqueue(connection, source)
            job = dict(connection.execute("SELECT * FROM learning_index_jobs WHERE id=?", (job_id,)).fetchone())
            existing = [row[0] for row in connection.execute("SELECT id FROM learning_chunks WHERE index_job_id=? ORDER BY ordinal", (job_id,))]
        if job["status"] == "ready" and (not hasattr(self.index, "contains") or self.index.contains(existing)):
            return "cached"
        if job["status"] == "failed" and not retry_failed:
            return "failed"
        try:
            with self.database.connect() as connection, connection:
                connection.execute("UPDATE learning_index_jobs SET status='running',attempts=attempts+1,last_error=NULL,updated_at=? WHERE id=?", (utc_now(), job_id))
            chunks = build_chunks(source, self.encoder.tokenizer, max_tokens=320)
            for ordinal, chunk in enumerate(chunks):
                chunk.update(id="lc-" + hashlib.sha256((job_id + str(ordinal)).encode()).hexdigest()[:32],
                    index_job_id=job_id, owner_user_id=source["owner_user_id"], record_id=source["id"],
                    session_id=source["session_id"], subject=source["subject"], index_version=self.index_version,
                    ordinal=ordinal, content_hash=hashlib.sha256(chunk["text"].encode()).hexdigest())
            vectors = self.encoder.encode_texts([chunk["text"] for chunk in chunks])
            if self.closed.is_set():
                raise RuntimeError("retrieval_closed")
            self.index.upsert(chunks, vectors)
            with self.database.connect() as connection, connection:
                if not self._current(connection, source):
                    raise RuntimeError("source_changed")
                for chunk in chunks:
                    connection.execute("""INSERT OR REPLACE INTO learning_chunks
                        (id,index_job_id,owner_user_id,record_id,session_id,kind,source_locator_json,text,content_hash,index_version,ordinal,created_at)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", (chunk["id"],job_id,source["owner_user_id"],source["id"],source["session_id"],
                        chunk["kind"],dump(chunk["source_locator"]),chunk["text"],chunk["content_hash"],self.index_version,chunk["ordinal"],utc_now()))
                connection.execute("UPDATE learning_index_jobs SET status='ready',last_error=NULL,updated_at=? WHERE id=?", (utc_now(),job_id))
            return "ready"
        except Exception as error:
            with self.database.connect() as connection, connection:
                connection.execute("UPDATE learning_index_jobs SET status='failed',last_error=?,updated_at=? WHERE id=?", (type(error).__name__,utc_now(),job_id))
            raise

    def backfill_sync(self, sources=None, retry_failed=False):
        with self.serial:
            self._resources()
            if sources is None:
                with self.database.connect() as connection:
                    sources = self.capture(connection)
            counts = {"ready": 0, "cached": 0, "failed": 0, "skipped": 0}
            for source in sources:
                if self.closed.is_set():
                    break
                try:
                    counts[self._index_source(source, retry_failed)] += 1
                except Exception as error:
                    self.last_error = type(error).__name__
                    counts["failed"] += 1
            return counts

    def _query_parts(self, queries):
        # Reserve tokens for the BGE query instruction and special tokens.
        parts = []
        for text in queries:
            tokens = self.encoder.tokenizer.encode(text, add_special_tokens=False)
            for offset in range(0, len(tokens), 350):
                parts.append(self.encoder.tokenizer.decode(tokens[offset:offset+350], skip_special_tokens=True))
        return parts

    def select_sync(self, sources, queries):
        with self.serial:
            trace = {"method":"chroma_semantic", "model":self.settings.retrieval_model,
                "revision":self.settings.retrieval_revision,"index_version":self.index_version,
                "distance":"cosine","max_distance":self.settings.retrieval_max_distance,"hits":[],"fallback":None}
            if not sources:
                trace["empty_reason"] = "no_completed_history"
                return Selection([],trace)
            # Scope belongs to the request, not to a caller-supplied query string.
            owners = {source["owner_user_id"] for source in sources}
            subjects = {normalize_subject(source["subject"]) for source in sources}
            if len(owners) != 1 or len(subjects) != 1:
                raise ValueError("Retrieval must be scoped to one student and subject")
            self._resources()
            counts = self.backfill_sync(sources, retry_failed=True)
            trace["indexing"] = counts
            if counts["failed"]:
                raise RuntimeError("index_error")
            all_parts = self._query_parts(queries)
            parts = all_parts[:8]
            trace["query_parts"] = len(parts)
            trace["query_parts_omitted"] = max(0,len(all_parts)-len(parts))
            hits = {}
            for vector in self.encoder.encode_texts(parts, query=True):
                for hit in self.index.query(vector, next(iter(owners)),next(iter(subjects)),
                        self.settings.retrieval_candidates,record_ids=[source["id"] for source in sources]):
                    if hit["distance"] <= self.settings.retrieval_max_distance and hit["distance"] < hits.get(hit["id"],2):
                        hits[hit["id"]] = hit["distance"]
            allowed = {source["id"]:source for source in sources}
            selected, used, count = {}, {}, 0
            with self.database.connect() as connection:
                for chunk_id,distance in sorted(hits.items(),key=lambda item:item[1]):
                    row = connection.execute("""SELECT ch.* FROM learning_chunks ch
                        JOIN learning_index_jobs j ON j.id=ch.index_job_id
                        WHERE ch.id=? AND ch.owner_user_id=? AND ch.index_version=? AND j.status='ready'
                        AND j.source_hash=?""", (chunk_id,next(iter(owners)),self.index_version,
                        # Resolve the actual source below; do not trust hit metadata.
                        self._chunk_source_hash(connection,chunk_id,allowed))).fetchone()
                    if not row or row["record_id"] not in allowed or used.get(row["record_id"],0) >= 2:
                        continue
                    source = allowed[row["record_id"]]
                    if not self._current(connection,source):
                        continue
                    excerpt = {"id":row["id"],"kind":row["kind"],"text":row["text"],"distance":distance,
                               "source_locator":parsed(row["source_locator_json"],{})}
                    record = selected.setdefault(source["id"], {key:source[key] for key in ("id","session_id","knowledge_json","details_json")})
                    record.setdefault("matched_excerpts",[]).append(excerpt)
                    used[source["id"]] = used.get(source["id"],0)+1
                    trace["hits"].append(dict(excerpt,record_id=source["id"]))
                    count += 1
                    if count >= self.settings.retrieval_max_chunks:
                        break
            if not selected:
                trace["empty_reason"] = "no_relevant_match"
            return Selection(list(selected.values()),trace)

    def _chunk_source_hash(self, connection, chunk_id, allowed):
        row = connection.execute("SELECT record_id FROM learning_chunks WHERE id=?",(chunk_id,)).fetchone()
        return source_hash(allowed[row[0]]) if row and row[0] in allowed else "not-allowed"

    async def select(self, sources, queries):
        if not self.settings.retrieval_enabled:
            return Selection([],{"method":"sqlite_knowledge_match","fallback":"retrieval_disabled"})
        try:
            future = asyncio.get_running_loop().run_in_executor(self.pool,self.select_sync,sources,queries)
            return await asyncio.wait_for(future,self.settings.retrieval_timeout_sec)
        except Exception as error:
            reason = "query_timeout" if isinstance(error,TimeoutError) else failure_reason(error)
            self.last_error = reason
            log.warning("Learning retrieval degraded: %s (%s)",reason,type(error).__name__)
            return Selection([],{"method":"sqlite_knowledge_match","fallback":reason,"index_version":self.index_version})

    def start(self):
        if self.settings.retrieval_enabled:
            self.worker = asyncio.create_task(self._worker())

    def _background(self):
        with self.serial:
            self._resources()
            if not self.discovered:
                with self.database.connect() as connection,connection:
                    connection.execute("UPDATE learning_index_jobs SET status='pending' WHERE status='running' AND index_version=?",(self.index_version,))
                    for source in self.capture(connection):
                        self.enqueue(connection,source)
                self.discovered = True
            with self.database.connect() as connection,connection:
                jobs = connection.execute("SELECT id,record_id,owner_user_id,source_hash FROM learning_index_jobs WHERE index_version=? AND (status='pending' OR (status='failed' AND attempts<3)) ORDER BY created_at LIMIT 10",(self.index_version,)).fetchall()
                sources = []
                for job in jobs:
                    current = self.capture(connection,job["owner_user_id"],record_id=job["record_id"])
                    if not current or source_hash(current[0]) != job["source_hash"]:
                        # A superseded job must not occupy the first batch forever.
                        connection.execute("UPDATE learning_index_jobs SET status='failed',attempts=MAX(attempts,3),last_error='source_changed',updated_at=? WHERE id=?",(utc_now(),job["id"]))
                        if current:
                            self.enqueue(connection,current[0])
                    else:
                        sources.extend(current)
            return self.backfill_sync(sources,retry_failed=True)

    async def _worker(self):
        while not self.closed.is_set():
            try:
                await asyncio.get_running_loop().run_in_executor(self.pool,self._background)
                self.last_error = None
            except Exception as error:
                self.last_error = failure_reason(error)
                log.warning("Learning index unavailable (%s); reports remain in SQLite",self.last_error)
            await asyncio.sleep(5 if self.last_error is None else 30)

    async def shutdown(self):
        if self.closed.is_set():
            return
        self.closed.set()
        if self.worker:
            self.worker.cancel()
            await asyncio.gather(self.worker,return_exceptions=True)
        # Queue close after the current native inference, not concurrently with it.
        close = self.pool.submit(self.index.close if hasattr(self.index,"close") else lambda:None)
        self.pool.shutdown(wait=False,cancel_futures=False)
        # wait_for(query) cannot terminate native inference. Preserve its queued
        # cleanup, but allow normal shutdown/test temporary-directory removal to
        # observe completion. shield prevents a deadline from cancelling close.
        try:
            await asyncio.wait_for(asyncio.shield(asyncio.wrap_future(close)),5)
        except TimeoutError:
            log.warning("Learning index cleanup is waiting for native inference")
        except Exception as error:
            log.warning("Learning index cleanup failed (%s)",type(error).__name__)
