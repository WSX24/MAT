"""Backend source, runtime storage and shared local configuration locations."""
from __future__ import annotations

import os
from pathlib import Path

MODULES_ROOT = Path(__file__).resolve().parent
BACKEND_ROOT = MODULES_ROOT.parent
REPO_ROOT = BACKEND_ROOT.parent
TEACHING_FLOW_SOURCE = MODULES_ROOT / "teaching_flow"
CLASSROOM_SOURCE = TEACHING_FLOW_SOURCE / "classroom"
PPT_AGENT_SOURCE = MODULES_ROOT / "ppt_agent"
PROMPT_TEMPLATE_SOURCE = MODULES_ROOT / "prompt_template"
INTEGRATION_SOURCE = MODULES_ROOT / "integration"


def runtime_path(variable: str, default: str | Path) -> Path:
    raw = os.environ.get(variable, "").strip()
    path = Path(raw).expanduser() if raw else Path(default)
    return (path if path.is_absolute() else REPO_ROOT / path).resolve()


def backend_env_file() -> Path:
    # Preserve the historical explicit override, with one shared default file.
    return runtime_path("PPT_AGENT_ENV_FILE", BACKEND_ROOT / ".env")


def ppt_env_file() -> Path:
    """Compatibility name for the same backend-wide configuration file."""
    return backend_env_file()


def load_env_file(path: str | Path, *, override: bool = False) -> Path | None:
    """Load only the named file; existing nonempty process values take precedence."""
    source = Path(path).expanduser()
    if not source.is_absolute():
        source = REPO_ROOT / source
    if not source.is_file():
        return None
    try:
        from dotenv import dotenv_values
        values = dotenv_values(source, interpolate=False, encoding="utf-8-sig")
    except ImportError:
        values = {}
        for line in source.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.removeprefix("export ").partition("=")
            values[key.strip()] = value.strip().strip('"').strip("'")
    for key, value in values.items():
        # Empty examples do not create process variables during normal filling.
        # An explicit DSH override may intentionally clear an existing setting.
        should_fill = value is not None and bool(value.strip()) and not os.environ.get(key, "").strip()
        if key and value is not None and (override or should_fill):
            os.environ[key] = value
    return source.resolve()


def load_backend_env(path: str | Path | None = None) -> Path | None:
    source = load_env_file(path or backend_env_file())
    # DSH_ENV_FILE is an intentional explicit override, never cwd discovery.
    extra = os.environ.get("DSH_ENV_FILE", "").strip()
    if extra and path is None:
        load_env_file(extra, override=True)
    return source


def storage_root() -> Path:
    load_backend_env()
    return runtime_path("MAT_STORAGE_PATH", BACKEND_ROOT / "storage")


def flow_runs_root() -> Path:
    return runtime_path("TEACHING_FLOW_RUNS_ROOT", storage_root() / "teaching_flow" / "runs")


def flow_state_root() -> Path:
    return runtime_path("TEACHING_FLOW_STATE_ROOT", storage_root() / "teaching_flow" / "state")


def flow_work_root() -> Path:
    return runtime_path("TEACHING_FLOW_WORK_ROOT", storage_root() / "teaching_flow" / "work")


def classroom_root() -> Path:
    return runtime_path("CLASSROOM_RUNTIME_ROOT", storage_root() / "classroom")


def ppt_runs_root() -> Path:
    return runtime_path("PPT_AGENT_RUNS_ROOT", storage_root() / "ppt_agent" / "runs")


def integration_templates_root() -> Path:
    return runtime_path("INTEGRATION_TEMPLATES_ROOT", storage_root() / "integration" / "templates")


def integration_ppt_root() -> Path:
    return runtime_path("INTEGRATION_PPT_ROOT", storage_root() / "integration" / "ppt")
