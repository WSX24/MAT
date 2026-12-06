"""MAT unified account, course and classroom API entry point."""
from __future__ import annotations
import argparse
import os


def _reload_settings():
    from backend.modules.paths import BACKEND_ROOT, REPO_ROOT, storage_root

    # Uvicorn's Windows watcher can add cwd even when reload_dirs is supplied.
    # Explicit directory exclusions also protect generated Python under storage.
    runtime = storage_root()
    scratch = REPO_ROOT / ".work"
    runtime.mkdir(parents=True, exist_ok=True)
    scratch.mkdir(parents=True, exist_ok=True)
    excluded = [runtime, BACKEND_ROOT / "storage", BACKEND_ROOT / "data",
                scratch, REPO_ROOT / "frontend", REPO_ROOT / "docs",
                REPO_ROOT / "ppt-master", BACKEND_ROOT / "tests",
                BACKEND_ROOT / "tools"]
    return {
        "reload_dirs": [str(BACKEND_ROOT / "app"), str(BACKEND_ROOT / "modules")],
        "reload_excludes": [str(path) for path in excluded if path.is_dir()],
    }


def main() -> None:
    from backend.modules.paths import load_backend_env
    load_backend_env()
    parser = argparse.ArgumentParser(description="MAT 统一后端；前端另起 frontend Vite 服务")
    parser.add_argument("--host", default=os.getenv("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8001")))
    parser.add_argument("--reload", action="store_true")
    parser.add_argument("--no-browser", action="store_true", help=argparse.SUPPRESS)
    options, _ = parser.parse_known_args()
    import uvicorn
    uvicorn.run("backend.app.main:app", host=options.host, port=options.port,
                reload=options.reload,
                **(_reload_settings() if options.reload else {}),
                log_level=os.getenv("LOG_LEVEL", "info"))


if __name__ == "__main__":
    main()
