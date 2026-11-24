from dataclasses import dataclass
from pathlib import Path
import os
import secrets
from backend.modules import paths

DEFAULT_ORIGINS = (
    "http://127.0.0.1:5173", "http://localhost:5173",
    "http://127.0.0.1:8001", "http://localhost:8001",
)

@dataclass(frozen=True)
class Settings:
    database_path: Path
    secret_key: str
    cookie_secure: bool = False
    trusted_origins: tuple[str, ...] = DEFAULT_ORIGINS
    storage_path: Path | None = None
    teaching_offline: bool = False

    @property
    def storage_root(self) -> Path:
        return self.storage_path or self.database_path.parent / "storage"

    @classmethod
    def from_environment(cls) -> "Settings":
        paths.load_backend_env()
        data_dir = paths.BACKEND_ROOT / "data"
        database_path = paths.runtime_path("MAT_DATABASE_PATH", data_dir / "mat.sqlite")
        secret = os.getenv("MAT_SECRET_KEY")
        if not secret:
            data_dir.mkdir(parents=True, exist_ok=True)
            secret_path = data_dir / ".csrf-secret"
            try:
                with secret_path.open("x", encoding="utf-8") as stream:
                    stream.write(secrets.token_urlsafe(48))
            except FileExistsError:
                pass
            secret = secret_path.read_text(encoding="utf-8").strip()
        if len(secret) < 32:
            raise ValueError("MAT_SECRET_KEY must contain at least 32 characters")
        origins = os.getenv("MAT_TRUSTED_ORIGINS")
        return cls(
            database_path=database_path,
            secret_key=secret,
            cookie_secure=os.getenv("MAT_COOKIE_SECURE", "false").lower() == "true",
            trusted_origins=tuple(v.strip().rstrip("/") for v in origins.split(",") if v.strip())
            if origins is not None else DEFAULT_ORIGINS,
            storage_path=paths.storage_root(),
            teaching_offline=os.getenv("MAT_TEACHING_OFFLINE", "false").lower() in ("true", "1"),
        )
