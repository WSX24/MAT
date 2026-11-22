from dataclasses import dataclass
from pathlib import Path
import os
import secrets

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

    @classmethod
    def from_environment(cls) -> "Settings":
        data_dir = Path(__file__).resolve().parents[1] / "data"
        database_path = Path(os.getenv("MAT_DATABASE_PATH", str(data_dir / "mat.sqlite")))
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
        )
