"""Authenticated classroom assembly, durable continuation and actual-event replay."""
from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import replace
import logging
from pathlib import Path
from uuid import uuid4

from fastapi import WebSocket, WebSocketDisconnect

from . import services
from .errors import ApiError
from .security import utc_now
from .teaching import dumps, loads, owned, owned_unit, safe_path

log = logging.getLogger(__name__)


class ClassroomRuntime:
    def __init__(self, teaching):
        self.teaching = teaching
        self.database = teaching.database
        self.live = {}
        self.sockets = {}
        self.reserved = set()
        self.lock = asyncio.Lock()

    async def sessions(self, owner, unit_id):
        async with self.lock:
            with self.database.connect() as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                unit = owned_unit(connection, unit_id, owner)
                if unit["ppt_status"] != "ready" or unit["script_status"] != "ready":
                    raise ApiError(409, "not_prepared", "请先生成本小节的 PPT 和授课脚本")
                row = connection.execute("SELECT * FROM sessions WHERE unit_id=? AND owner_user_id=?", (unit_id, owner)).fetchone()
                resumed = row is not None
                if row and row["completion_reason"] == "natural_completion":
                    raise ApiError(409, "completed", "本小节已经学完，请使用课堂回放")
                if not row:
                    session_id = "se-" + uuid4().hex
                    connection.execute("INSERT INTO sessions(id,owner_user_id,unit_id,profile_id,status,started_at) VALUES (?,?,?,?,'paused',?)", (session_id, owner, unit_id, owner, utc_now()))
                    row = connection.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
                return {"session_id": row["id"], "resumed": resumed, "position": {"slide": row["position_slide"], "unit_index": row["position_unit"]}, "ws_url": "/ws/classroom/" + row["id"]}

    def detail(self, owner, session_id):
        with self.database.connect() as connection:
            row = owned(connection, "sessions", session_id, owner)
        return {key: row[key] for key in ("id", "unit_id", "status", "started_at", "ended_at", "elapsed_sec", "position_slide", "position_unit", "qa_count", "completion_reason")} | {"session_id": session_id, "completed": row["completion_reason"] == "natural_completion"}

    def recap(self, owner, session_id):
        with self.database.connect() as connection:
            row = owned(connection, "sessions", session_id, owner)
            report = connection.execute("SELECT report_json FROM classroom_reports WHERE session_id=?", (session_id,)).fetchone()
        if report:
            return loads(report[0], {})
        return {"session_id": session_id, "completed": False, "elapsed_sec": row["elapsed_sec"], "qa_count": row["qa_count"], "topics": [], "summary": "课堂尚未学完，可以继续上课。"}

    async def end(self, owner, session_id):
        with self.database.connect() as connection:
            owned(connection, "sessions", session_id, owner)
        runner = self.live.get(session_id)
        if runner:
            await runner.close()
            self._checkpoint(session_id, runner)
            socket = self.sockets.get(session_id)
            if socket:
                with suppress(Exception):
                    await socket.close(code=1000)
        else:
            with self.database.connect() as connection, connection:
                connection.execute("UPDATE sessions SET status='paused' WHERE id=? AND completion_reason IS NULL", (session_id,))
        return {"ok": True, "recap": self.recap(owner, session_id)}

    def replay(self, owner, session_id, after_seq=0, limit=1000):
        with self.database.connect() as connection:
            row = owned(connection, "sessions", session_id, owner)
            if row["completion_reason"] != "natural_completion":
                raise ApiError(409, "not_completed", "本节课尚未学完，请先继续上课")
            frames = connection.execute("SELECT seq,offset_ms,kind,payload_json FROM classroom_events WHERE session_id=? AND seq>? ORDER BY seq LIMIT ?", (session_id, after_seq, limit + 1)).fetchall()
            duration = connection.execute("SELECT COALESCE(MAX(offset_ms),0) FROM classroom_events WHERE session_id=?", (session_id,)).fetchone()[0]
        more = len(frames) > limit
        frames = frames[:limit]
        return {"session_id": session_id, "duration_sec": max(duration / 1000, row["elapsed_sec"]), "events": [{"seq": frame["seq"], "offset_ms": frame["offset_ms"], "kind": frame["kind"], "payload": loads(frame["payload_json"], {})} for frame in frames], "next_cursor": frames[-1]["seq"] if more else None}

    def archive(self, session_id, frame, offset_ms):
        with self.database.connect() as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            previous = connection.execute("SELECT COALESCE(MAX(seq),0),COALESCE(MAX(offset_ms),0) FROM classroom_events WHERE session_id=?", (session_id,)).fetchone()
            connection.execute("INSERT INTO classroom_events VALUES (?,?,?,?,?,?)", (session_id, previous[0] + 1, max(previous[1], int(offset_ms)), frame["kind"], dumps(frame), utc_now()))

    def _checkpoint(self, session_id, runner):
        if runner.machine is None:
            return
        checkpoint = runner.export_checkpoint()
        with self.database.connect() as connection, connection:
            connection.execute("UPDATE sessions SET checkpoint_json=? WHERE id=?", (dumps(checkpoint), session_id))

    def _complete(self, owner, session_id, reason, recap):
        if reason != "natural_completion":
            return
        now = utc_now()
        with self.database.connect() as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            session = owned(connection, "sessions", session_id, owner)
            unit = owned_unit(connection, session["unit_id"], owner)
            course = owned(connection, "courses", unit["course_id"], owner)
            frames = [loads(row[0], {}) for row in connection.execute("SELECT payload_json FROM classroom_events WHERE session_id=? AND kind IN ('student_input','transcript','segment_start') ORDER BY seq", (session_id,))]
            questions = [frame["text"] for frame in frames if frame.get("kind") == "student_input"]
            transcript = [frame for frame in frames if frame.get("kind") == "transcript"]
            reexplains = sum(1 for frame in frames if frame.get("kind") == "segment_start" and frame.get("seg_kind") in ("rephrase", "reexplain"))
            report = dict(recap, session_id=session_id, unit_id=unit["id"], completed=True, completion_reason=reason, questions=questions, transcript=transcript, reexplain_count=reexplains, knowledge_points=loads(unit["knowledge_json"], []))
            report["summary"] = f"已完成《{unit['title']}》，课堂互动 {recap.get('qa_count', 0)} 次。"
            inserted = connection.execute("INSERT OR IGNORE INTO classroom_reports VALUES (?,?,?,?,?)", (session_id, owner, unit["id"], dumps(report), now)).rowcount
            connection.execute("UPDATE sessions SET status='ended',completion_reason=?,ended_at=COALESCE(ended_at,?),elapsed_sec=? WHERE id=?", (reason, now, recap.get("elapsed_sec", 0), session_id))
            if not inserted:
                return
            # Only facts from this completed classroom are recorded. No inferred
            # mastery scores are fabricated from attendance or question counts.
            details = {key: report[key] for key in ("elapsed_sec", "qa_count", "reexplain_count", "questions", "summary")}
            details["topics"] = recap.get("topics", [])
            details["qa_pairs"] = recap.get("qa_pairs", [])
            details["report_url"] = f"/api/v1/sessions/{session_id}/report"
            record_id = "lr-" + uuid4().hex
            connection.execute("INSERT INTO learning_records VALUES (?,?,?,?,?,?,?,?)", (record_id, owner, unit["course_id"], unit["id"], session_id, unit["knowledge_json"], dumps(details), now))
            # Durable intent belongs to the completion transaction; embedding
            # happens later in the single retrieval worker, never in this lock.
            try:
                self.teaching.retrieval.enqueue_record(connection,owner,record_id)
            except Exception as error:
                log.warning("Learning index enqueue deferred (%s); startup will reconcile",type(error).__name__)
            connection.execute("INSERT INTO learning_stats VALUES (?,?,?,?,?,?) ON CONFLICT(owner_user_id) DO UPDATE SET completed_lessons=completed_lessons+1,study_sec=study_sec+excluded.study_sec,qa_count=qa_count+excluded.qa_count,reexplain_count=reexplain_count+excluded.reexplain_count,updated_at=excluded.updated_at", (owner, 1, recap.get("elapsed_sec", 0), recap.get("qa_count", 0), reexplains, now))
            previous = connection.execute("SELECT r.id,u.title FROM learning_records r JOIN units u ON u.id=r.unit_id JOIN courses c ON c.id=r.course_id WHERE r.owner_user_id=? AND c.subject IS ? ORDER BY r.rowid DESC LIMIT 10", (owner, course["subject"])).fetchall()
            summary = "最近已完成：" + "、".join(row["title"] for row in previous)
            connection.execute("INSERT INTO learning_summaries VALUES (?,?,?,?,?) ON CONFLICT(owner_user_id,subject) DO UPDATE SET summary_text=excluded.summary_text,sources_json=excluded.sources_json,updated_at=excluded.updated_at", (owner, course["subject"] or "其他", summary, dumps([row["id"] for row in previous]), now))

    def _course(self, unit):
        from backend.modules.teaching_flow.classroom.course import Course, parse_plan_routes
        from backend.modules.teaching_flow.classroom.deck.schema import DeckDoc
        from backend.modules.teaching_flow.classroom.script_gen import LessonPlan, build_lesson_script
        directory = Path(unit["deck_dir"] or "")
        deck = DeckDoc.load(safe_path(directory / "deck.json", self.teaching.root))
        document = loads(safe_path(directory / "plan.json", self.teaching.root).read_text(encoding="utf-8"), {})
        plan = LessonPlan.from_dict(document)
        script = build_lesson_script(deck, plan)
        if not script.units:
            raise ApiError(409, "invalid_script", "授课脚本为空，请检查备课结果")
        script.routes, _ = parse_plan_routes(document.get("routes"), len(script.units))
        return Course(script=script, mode="deck", deck=deck, plan=plan)

    async def websocket(self, websocket: WebSocket, session_id):
        # Authenticate before accepting; no resource identifiers grant access.
        try:
            identity = services.authenticate(self.database, websocket.cookies.get("mat_session", ""))
            owner = identity[0].id
            if websocket.headers.get("origin") not in self.teaching.settings.trusted_origins:
                raise ApiError(403, "origin_forbidden", "请求来源不被允许")
            with self.database.connect() as connection:
                session = owned(connection, "sessions", session_id, owner)
                unit = owned_unit(connection, session["unit_id"], owner)
            if session["completion_reason"] == "natural_completion":
                raise ApiError(409, "completed", "已经完成的课堂仅可回放")
            async with self.lock:
                if session_id in self.reserved:
                    raise ApiError(409, "classroom_busy", "这节课正在其他页面上课")
                self.reserved.add(session_id)
        except ApiError as error:
            await websocket.close(code={401: 4401, 403: 4403, 404: 4404}.get(error.status, 4409))
            return

        runner = None
        context = self.database.connect()
        connection = context.__enter__()
        try:
            from backend.modules.teaching_flow.classroom.studio.runner import SessionRunner, rate_string
            from backend.modules.teaching_flow.classroom.speech import TTS
            await websocket.accept()
            self.sockets[session_id] = websocket
            course = self._course(unit)
            with self.database.connect() as lookup:
                snapshot = lookup.execute("SELECT s.payload_json FROM preparation_jobs j JOIN profile_snapshots s ON s.id=j.snapshot_id WHERE j.unit_id=? AND j.ppt_status='ready' ORDER BY j.rowid DESC LIMIT 1", (unit["id"],)).fetchone()
            settings = replace(self.teaching.engine_settings(self.teaching.root / "audio" / session_id), student_context_json=snapshot[0] if snapshot else "")
            checkpoint = loads(session["checkpoint_json"], None)
            voices = {}

            def tts_for(rate=None):
                chosen = rate or settings.tts_rate
                if chosen not in voices:
                    voices[chosen] = TTS(settings.tts_enabled, settings.tts_voice, chosen, settings.cache_dir)
                return voices[chosen]

            async def send(kind, payload):
                frame = dict(payload, kind=kind, ts=utc_now())
                if kind == "page":
                    frame["media_base"] = f"/api/v1/units/{unit['id']}/media/"
                if kind == "recap":
                    frame["completed"] = runner.completion_reason == "natural_completion"
                if kind == "audio" and frame.get("b64"):
                    # Embedded actual audio remains replayable without exposing
                    # server-local cache routes or requiring another synthesis.
                    frame["url"] = None
                elapsed = runner._elapsed() if runner and runner.machine else session["elapsed_sec"]
                self.archive(session_id, frame, elapsed * 1000)
                if runner and runner.machine and kind in {"state", "segment_start", "segment_end", "page", "transcript", "recap"}:
                    self._checkpoint(session_id, runner)
                try:
                    await websocket.send_json(frame)
                except (RuntimeError, WebSocketDisconnect):
                    pass

            async def complete(reason, recap):
                self._complete(owner, session_id, reason, dict(recap, qa_pairs=list(runner.state.qa_history)))

            initial_rate = rate_string(checkpoint.get("rate", 1)) if checkpoint else None
            runner = SessionRunner(session=session, unit=unit, profile={"id": owner, "name": "学生"}, send=send, conn=connection, settings=settings, course=course, tts=tts_for(initial_rate), tts_factory=tts_for, restore_checkpoint=checkpoint, on_complete=complete)
            self.live[session_id] = runner
            await runner.start()
            while True:
                message = await websocket.receive_json()
                # Session revocation (logout/account switch/expiry) invalidates
                # an already-open socket before another action is processed.
                services.authenticate(self.database, websocket.cookies.get("mat_session", ""))
                if runner.completion_reason == "natural_completion":
                    continue
                kind = message.get("t")
                if kind == "input":
                    text = str(message.get("text", "")).strip()
                    if text and len(text) <= 6000:
                        self.archive(session_id, {"kind": "student_input", "text": text, "via": "text", "ts": utc_now()}, runner._elapsed() * 1000)
                        await runner.on_input(text, via="text")
                elif kind == "speech_done":
                    seq = message.get("seq", 0)
                    if isinstance(seq, int):
                        await runner.on_speech_done(seq)
                elif kind == "rate":
                    await runner.on_rate(message.get("value", 1))
                elif kind == "cmd":
                    command = message.get("cmd")
                    if command == "finish":
                        await runner.pause()
                        break
                    if command in {"pause", "resume", "prev", "next"}:
                        await runner.on_command(command)
        except WebSocketDisconnect:
            pass
        except ApiError:
            with suppress(Exception):
                await websocket.close(code=4401)
        except Exception:
            log.exception("Classroom connection failed: %s", session_id)
            with suppress(Exception):
                await websocket.send_json({"kind": "notify", "level": "error", "text": "课堂连接中断，已保存进度，请稍后继续。"})
                await websocket.close(code=1011)
        finally:
            try:
                if runner:
                    await runner.close()
                    self._checkpoint(session_id, runner)
            finally:
                context.__exit__(None, None, None)
                self.live.pop(session_id, None)
                self.sockets.pop(session_id, None)
                self.reserved.discard(session_id)

    async def shutdown(self):
        for session_id, runner in list(self.live.items()):
            await runner.close()
            self._checkpoint(session_id, runner)
            socket = self.sockets.get(session_id)
            if socket:
                with suppress(Exception):
                    await socket.close(code=1001)

