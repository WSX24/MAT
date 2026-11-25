"""Read-only launcher checks. Never load a model, open a database or print keys."""
from __future__ import annotations

import importlib.metadata
import json
import os
from pathlib import Path
import re
import sys

from backend.app.config import DEFAULT_ORIGINS, Settings
from backend.modules import paths


def missing_packages(requirements: Path) -> list[str]:
    """Check runtime distributions without importing expensive native modules."""
    missing = []
    for line in requirements.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^([A-Za-z0-9][A-Za-z0-9_.-]*)", line.strip())
        if not match:
            continue
        name = match[1]
        try:
            importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            missing.append(name)
    return missing


def model_ready(folder: Path, model: str, revision: str) -> bool:
    try:
        manifest = json.loads((folder / "mat-model.json").read_text(encoding="utf-8"))
        if manifest.get("model") != model or manifest.get("revision") != revision:
            return False
        required = ("config.json", "modules.json", "tokenizer.json", "tokenizer_config.json",
                    "1_Pooling/config.json", "model.safetensors")
        return all((folder / name).is_file() and (folder / name).stat().st_size > 0 for name in required)
    except (OSError, ValueError, AttributeError):
        return False


def inspect_environment() -> dict:
    paths.load_backend_env()
    storage = paths.storage_root()
    folder = paths.runtime_path("MAT_EMBEDDING_PATH", storage / "models" / "bge-small-zh-v1.5")
    model = os.getenv("MAT_EMBEDDING_MODEL", Settings.__dataclass_fields__["retrieval_model"].default)
    revision = os.getenv("MAT_EMBEDDING_REVISION", Settings.__dataclass_fields__["retrieval_revision"].default)
    offline = os.getenv("MAT_TEACHING_OFFLINE", "false").lower() in ("true", "1")
    enabled = os.getenv("MAT_RETRIEVAL_ENABLED", "true").lower() in ("true", "1") and not offline
    return {
        "python": sys.executable,
        "missing_packages": missing_packages(paths.BACKEND_ROOT / "requirements.txt"),
        "env_file": str(paths.backend_env_file()),
        "env_exists": paths.backend_env_file().is_file(),
        "api_key_configured": bool(os.getenv("DEEPSEEK_API_KEY", "").strip()),
        "retrieval_enabled": enabled,
        "model_ready": model_ready(folder, model, revision),
        "model_path": str(folder),
        "storage_path": str(storage),
        "trusted_origins": os.getenv("MAT_TRUSTED_ORIGINS", ",".join(DEFAULT_ORIGINS)),
        "vendor_ready": (paths.REPO_ROOT / "ppt-master/skills/ppt-master/scripts/svg_to_pptx.py").is_file(),
        "frontend_ready": (paths.REPO_ROOT / "frontend/node_modules/vite/bin/vite.js").is_file(),
    }


if __name__ == "__main__":
    print(json.dumps(inspect_environment(), ensure_ascii=True))
