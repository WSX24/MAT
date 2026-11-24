"""Authenticated HTTP and WebSocket boundary for owned teaching resources."""
from inspect import isawaitable
from pathlib import Path

from fastapi import Depends, Query, Request, WebSocket
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from .errors import ApiError
from .teaching import loads, owned, owned_unit, safe_path


class TeachingInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BuilderInput(TeachingInput):
    message: str = Field(min_length=1, max_length=8000)


class RevisionInput(TeachingInput):
    expected_revision: int = Field(ge=1)


class MessageInput(RevisionInput):
    text: str = Field(min_length=1, max_length=8000)


class RequirementsInput(RevisionInput):
    accepted: bool
    feedback: str = Field(default="", max_length=8000)


class PptInput(TeachingInput):
    confirm_out_of_order: bool = False


class SessionInput(TeachingInput):
    unit_id: str = Field(min_length=1, max_length=128)


async def result(value):
    return await value if isawaitable(value) else value


def register_teaching(app, current_session, require_csrf):
    """Register the unified API without starting another application/server."""
    prefix = "/api/v1"

    def writing_identity(request: Request, identity=Depends(current_session), _=Depends(require_csrf)):
        if request.headers.get("x-expected-user") != identity[0].id:
            raise ApiError(409, "account_changed", "当前账号已变更，请刷新页面后重试")
        return identity

    @app.get(prefix + "/course-builder/sessions")
    def builders(request: Request, identity=Depends(current_session)):
        return request.app.state.teaching.builder_list(identity[0].id)

    @app.post(prefix + "/course-builder/sessions", status_code=201)
    async def create_builder(body: BuilderInput, request: Request, identity=Depends(writing_identity)):
        return await result(request.app.state.teaching.create_builder(identity[0].id, body.message))

    @app.get(prefix + "/course-builder/sessions/{session_id}")
    def builder(session_id: str, request: Request, identity=Depends(current_session)):
        return request.app.state.teaching.builder(identity[0].id, session_id)

    @app.post(prefix + "/course-builder/sessions/{session_id}/messages")
    async def message(session_id: str, body: MessageInput, request: Request, identity=Depends(writing_identity)):
        return await result(request.app.state.teaching.message(identity[0].id, session_id, body.text, body.expected_revision))

    @app.post(prefix + "/course-builder/sessions/{session_id}/confirm-requirements", status_code=202)
    async def confirm_requirements(session_id: str, body: RequirementsInput, request: Request, identity=Depends(writing_identity)):
        return await result(request.app.state.teaching.confirm_requirements(identity[0].id, session_id, body.expected_revision, body.accepted, body.feedback))

    @app.post(prefix + "/course-builder/sessions/{session_id}/outline/confirm", status_code=202)
    async def confirm_outline(session_id: str, body: RevisionInput, request: Request, identity=Depends(writing_identity)):
        return await result(request.app.state.teaching.confirm_outline(identity[0].id, session_id, body.expected_revision))

    @app.get(prefix + "/courses")
    def courses(request: Request, identity=Depends(current_session)):
        return request.app.state.teaching.course_list(identity[0].id)

    @app.get(prefix + "/courses/{course_id}")
    def course(course_id: str, request: Request, identity=Depends(current_session)):
        return request.app.state.teaching.course(identity[0].id, course_id)

    @app.get(prefix + "/units/{unit_id}")
    def unit(unit_id: str, request: Request, identity=Depends(current_session)):
        return request.app.state.teaching.unit(identity[0].id, unit_id)

    @app.get(prefix + "/units/{unit_id}/ppt")
    def preparation(unit_id: str, request: Request, identity=Depends(current_session)):
        return request.app.state.teaching.preparation(identity[0].id, unit_id)

    @app.get(prefix + "/units/{unit_id}/media/{name:path}")
    def media(unit_id: str, name: str, request: Request, identity=Depends(current_session)):
        with request.app.state.database.connect() as connection:
            row = owned_unit(connection, unit_id, identity[0].id)
        if not row.get("deck_dir"):
            raise ApiError(404, "not_found", "找不到课件资源")
        media_root = (Path(row["deck_dir"]) / "media").resolve()
        if not media_root.is_relative_to(request.app.state.settings.storage_root.resolve()):
            raise ApiError(404, "not_found", "找不到课件资源")
        return FileResponse(safe_path(media_root / name, media_root))

    @app.get(prefix + "/me/learning-records")
    def learning_records(request: Request, identity=Depends(current_session)):
        with request.app.state.database.connect() as connection:
            records = connection.execute("SELECT r.*,u.title,c.subject FROM learning_records r JOIN units u ON u.id=r.unit_id JOIN courses c ON c.id=r.course_id WHERE r.owner_user_id=? ORDER BY r.created_at DESC,r.id DESC LIMIT 100", (identity[0].id,)).fetchall()
        items = []
        for row in records:
            details = loads(row["details_json"], {})
            items.append({key: row[key] for key in ("id", "session_id", "unit_id", "course_id", "title", "subject", "created_at")} | {"summary": details.get("summary", ""), "details": details})
        return {"items": items}

    @app.get(prefix + "/me/learning-stats")
    def learning_stats(request: Request, identity=Depends(current_session)):
        with request.app.state.database.connect() as connection:
            row = connection.execute("SELECT * FROM learning_stats WHERE owner_user_id=?", (identity[0].id,)).fetchone()
        return {"completed_units": row["completed_lessons"] if row else 0, "elapsed_sec": row["study_sec"] if row else 0, "qa_count": row["qa_count"] if row else 0, "reexplain_count": row["reexplain_count"] if row else 0}

    @app.post(prefix + "/units/{unit_id}/ppt", status_code=202)
    async def prepare(unit_id: str, body: PptInput, request: Request, identity=Depends(writing_identity)):
        return await result(request.app.state.teaching.start_ppt(identity[0].id, unit_id, body.confirm_out_of_order))

    @app.post(prefix + "/units/{unit_id}/script/retry", status_code=202)
    async def retry_script(unit_id: str, request: Request, identity=Depends(writing_identity)):
        return await result(request.app.state.teaching.retry_script(identity[0].id, unit_id))

    @app.get(prefix + "/files/{artifact_id}")
    def artifact(artifact_id: str, request: Request, identity=Depends(current_session)):
        with request.app.state.database.connect() as connection:
            row = owned(connection, "artifacts", artifact_id, identity[0].id)
        path = safe_path(row["path"], request.app.state.settings.storage_root)
        return FileResponse(path, filename=path.name)

    @app.post(prefix + "/sessions", status_code=201)
    async def start_session(body: SessionInput, request: Request, identity=Depends(writing_identity)):
        return await result(request.app.state.classroom.sessions(identity[0].id, body.unit_id))

    @app.get(prefix + "/sessions/{session_id}")
    async def session(session_id: str, request: Request, identity=Depends(current_session)):
        return await result(request.app.state.classroom.detail(identity[0].id, session_id))

    @app.post(prefix + "/sessions/{session_id}/end")
    async def end(session_id: str, request: Request, identity=Depends(writing_identity)):
        return await result(request.app.state.classroom.end(identity[0].id, session_id))

    @app.get(prefix + "/sessions/{session_id}/recap")
    async def recap(session_id: str, request: Request, identity=Depends(current_session)):
        return await result(request.app.state.classroom.recap(identity[0].id, session_id))

    @app.get(prefix + "/sessions/{session_id}/report")
    async def report(session_id: str, request: Request, identity=Depends(current_session)):
        runtime = request.app.state.classroom
        if hasattr(runtime, "report"):
            return await result(runtime.report(identity[0].id, session_id))
        return await result(runtime.recap(identity[0].id, session_id))

    @app.get(prefix + "/sessions/{session_id}/replay")
    async def replay(session_id: str, request: Request, after_seq: int = Query(0, ge=0), limit: int = Query(500, ge=1, le=1000), identity=Depends(current_session)):
        return await result(request.app.state.classroom.replay(identity[0].id, session_id, after_seq, limit))

    @app.websocket("/ws/classroom/{session_id}")
    async def classroom_websocket(websocket: WebSocket, session_id: str):
        await websocket.app.state.classroom.websocket(websocket, session_id)
