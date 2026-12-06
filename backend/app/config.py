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
    # Explicit Settings instances stay network/model-free unless opted in.
    retrieval_enabled: bool = False
    retrieval_model: str = "BAAI/bge-small-zh-v1.5"
    retrieval_revision: str = "7999e1d3359715c523056ef9478215996d62a620"
    retrieval_path: Path | None = None
    retrieval_model_path: Path | None = None
    retrieval_timeout_sec: float = 30.0
    retrieval_max_distance: float = 0.38
    retrieval_candidates: int = 20
    retrieval_max_chunks: int = 5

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
            retrieval_enabled=os.getenv("MAT_RETRIEVAL_ENABLED", "true").lower() in ("true", "1")
                and os.getenv("MAT_TEACHING_OFFLINE", "false").lower() not in ("true", "1"),
            retrieval_model=os.getenv("MAT_EMBEDDING_MODEL", "BAAI/bge-small-zh-v1.5"),
            retrieval_revision=os.getenv("MAT_EMBEDDING_REVISION", "7999e1d3359715c523056ef9478215996d62a620"),
            retrieval_path=paths.runtime_path("MAT_VECTOR_PATH", paths.storage_root() / "vector_index"),
            retrieval_model_path=paths.runtime_path("MAT_EMBEDDING_PATH", paths.storage_root() / "models" / "bge-small-zh-v1.5"),
            retrieval_timeout_sec=max(1, min(60, float(os.getenv("MAT_RETRIEVAL_TIMEOUT", "30")))),
            retrieval_max_distance=max(0, min(2, float(os.getenv("MAT_RETRIEVAL_MAX_DISTANCE", "0.38")))),
            retrieval_candidates=max(1, min(100, int(os.getenv("MAT_RETRIEVAL_CANDIDATES", "20")))),
            retrieval_max_chunks=max(1, min(10, int(os.getenv("MAT_RETRIEVAL_MAX_CHUNKS", "5")))),
        )
