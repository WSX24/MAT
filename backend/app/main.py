from collections import defaultdict, deque
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime
import hmac
import logging
import sqlite3
from threading import Lock
import time
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from .config import Settings
from .database import Database
from .errors import ApiError
from .schemas import LoginInput, ProfileOut, ProfilePatch, RegisterInput, UserOut
from .security import CSRF_SECONDS, SESSION_SECONDS, csrf_token, valid_csrf
from . import services


class AuthLimiter:
    """Single-process attempt limits. Never retain passwords, bodies or raw tokens."""
    def __init__(self):
        self.attempts: dict[tuple, deque] = defaultdict(deque)
        self.lock = Lock()

    def check(self, request: Request):
        key = (request.client.host if request.client else "unknown", request.url.path)
        limit = 10 if request.url.path.endswith("register") else 30
        now = time.monotonic()
        with self.lock:
            if len(self.attempts) > 10000:
                self.attempts = defaultdict(deque, {k: v for k, v in self.attempts.items() if v and v[-1] > now - 60})
            entries = self.attempts[key]
            while entries and entries[0] <= now - 60:
                entries.popleft()
            if len(entries) >= limit:
                raise ApiError(429, "rate_limited", "操作过于频繁，请稍后重试")
            entries.append(now)


def require_csrf(request: Request):
    settings = request.app.state.settings
    origin = request.headers.get("origin")
    if not origin and request.headers.get("referer"):
        referer = urlsplit(request.headers["referer"])
        origin = f"{referer.scheme}://{referer.netloc}"
    if origin not in settings.trusted_origins:
        raise ApiError(403, "origin_forbidden", "请求来源不被允许")
    cookie = request.cookies.get("mat_csrf", "")
    header = request.headers.get("x-csrf-token", "")
    if not cookie or not header or not hmac.compare_digest(cookie.encode(), header.encode()) or not valid_csrf(
        cookie, settings.secret_key, request.cookies.get("mat_session", "")
    ):
        raise ApiError(403, "csrf_invalid", "页面凭据已过期，请重试")


def current_session(request: Request):
    return services.authenticate(request.app.state.database, request.cookies.get("mat_session", ""))


def set_csrf(response: Response, settings: Settings, session_token: str = "") -> str:
    value = csrf_token(settings.secret_key, session_token)
    response.set_cookie("mat_csrf", value, max_age=CSRF_SECONDS, httponly=True, secure=settings.cookie_secure, samesite="lax", path="/")
    return value


def auth_response(response: Response, settings: Settings, result, onboarding=False):
    user, session, raw = result
    response.set_cookie(
        "mat_session", raw, max_age=SESSION_SECONDS,
        expires=datetime.fromisoformat(session.expires_at.replace("Z", "+00:00")),
        httponly=True, secure=settings.cookie_secure, samesite="lax", path="/",
    )
    data = {"user": UserOut(**asdict(user)).model_dump(), "expires_at": session.expires_at, "csrf_token": set_csrf(response, settings, raw)}
    if onboarding:
        data["profile_onboarding_required"] = True
    return data


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_environment()
    database = Database(settings.database_path)
    from .teaching import TeachingService
    from .teaching_runtime import ClassroomRuntime
    from .teaching_routes import register_teaching
    teaching = TeachingService(database, settings)
    classroom = ClassroomRuntime(teaching)

    @asynccontextmanager
    async def lifespan(app):
        database.initialize()
        teaching.startup()
        teaching.retrieval.start()
        try:
            yield
        finally:
            await classroom.shutdown()
            await teaching.shutdown()

    app = FastAPI(title="MAT 智能教学平台", version="0.2.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.database = database
    app.state.teaching = teaching
    app.state.classroom = classroom
    register_teaching(app, current_session, require_csrf)
    limiter = AuthLimiter()

    @app.middleware("http")
    async def private_responses(request: Request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(ApiError)
    async def api_error(request, error):
        return JSONResponse(status_code=error.status, content={"ok": False, "code": error.code, "message": error.message, "field_errors": error.field_errors})

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request, error):
        fields = {}
        for item in error.errors():
            key = ".".join(str(part) for part in item["loc"] if part != "body") or "form"
            message = item["msg"].removeprefix("Value error, ")
            if item["type"] != "value_error":
                message = "请检查此项的格式、长度或取值范围"
            if message == "两次密码不一致":
                key = "password_confirm"
            fields.setdefault(key, []).append(message)
        # Never include Pydantic's input field: it can contain the password.
        return JSONResponse(status_code=422, content={"ok": False, "code": "invalid", "message": "请检查填写内容", "field_errors": fields})

    @app.exception_handler(sqlite3.OperationalError)
    async def database_busy(request, error):
        logging.getLogger(__name__).exception("Account storage unavailable")
        return JSONResponse(status_code=503, content={"ok": False, "code": "storage_unavailable", "message": "资料存储暂时不可用，请稍后重试"})

    @app.get("/api/health")
    def health():
        with database.connect() as connection:
            connection.execute("SELECT 1")
        return {"ok": True, "service": "mat-backend", "version": "0.2.0"}

    @app.get("/api/v1/auth/csrf")
    def csrf(request: Request, response: Response):
        return {"csrf_token": set_csrf(response, settings, request.cookies.get("mat_session", ""))}

    @app.post("/api/v1/auth/register", status_code=201, dependencies=[Depends(require_csrf)])
    def register(body: RegisterInput, request: Request, response: Response):
        limiter.check(request)
        result = services.register(database, str(body.email), body.password, request.cookies.get("mat_session", ""))
        return auth_response(response, settings, result, onboarding=True)

    @app.post("/api/v1/auth/login", dependencies=[Depends(require_csrf)])
    def login(body: LoginInput, request: Request, response: Response):
        limiter.check(request)
        result = services.login(database, str(body.email), body.password, request.cookies.get("mat_session", ""))
        return auth_response(response, settings, result)

    @app.post("/api/v1/auth/logout", status_code=204, dependencies=[Depends(require_csrf)])
    def logout(request: Request):
        with database.connect() as connection, connection:
            services.revoke(connection, request.cookies.get("mat_session", ""))
        response = Response(status_code=204)
        response.delete_cookie("mat_session", path="/", secure=settings.cookie_secure, httponly=True, samesite="lax")
        response.delete_cookie("mat_csrf", path="/", secure=settings.cookie_secure, httponly=True, samesite="lax")
        return response

    @app.get("/api/v1/auth/me")
    def me(identity=Depends(current_session)):
        user, session = identity
        return {"user": UserOut(**asdict(user)).model_dump(), "expires_at": session.expires_at}

    @app.get("/api/v1/me/profile", response_model=ProfileOut)
    def profile(identity=Depends(current_session)):
        return services.get_profile(database, identity[0].id)

    @app.patch("/api/v1/me/profile", response_model=ProfileOut, dependencies=[Depends(require_csrf)])
    def patch_profile(body: ProfilePatch, request: Request, identity=Depends(current_session)):
        if request.headers.get("x-expected-user") != identity[0].id:
            raise ApiError(409, "account_changed", "当前登录账号已变化，请重新载入资料后再保存")
        return services.update_profile(database, identity[0].id, body)

    return app


app = create_app()
