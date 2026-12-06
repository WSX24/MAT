"""Isolate import-time engine configuration before any backend test collects."""
import os
from pathlib import Path
import socket
import tempfile

import pytest


def pytest_configure(config):
    sandbox = tempfile.TemporaryDirectory(prefix="mat-pytest-imports-")
    config._mat_import_sandbox = sandbox
    root = Path(sandbox.name)
    values = {
        "PPT_AGENT_ENV_FILE": str(root / "test.env"),
        "DSH_ENV_FILE": str(root / "test.env"),
        "MAT_STORAGE_PATH": str(root / "storage"),
        "MAT_DATABASE_PATH": str(root / "accounts.sqlite"),
        "CLASSROOM_DB": str(root / "classroom.sqlite"),
        "CLASSROOM_RUNTIME_ROOT": str(root / "storage" / "classroom"),
        "CLASSROOM_DECKS_ROOT": str(root / "storage" / "classroom" / "decks"),
        "TEACHING_FLOW_RUNS_ROOT": str(root / "storage" / "teaching_flow" / "runs"),
        "TEACHING_FLOW_STATE_ROOT": str(root / "storage" / "teaching_flow" / "state"),
        "TEACHING_FLOW_WORK_ROOT": str(root / "storage" / "teaching_flow" / "work"),
        "PPT_AGENT_RUNS_ROOT": str(root / "storage" / "ppt_agent" / "runs"),
        "INTEGRATION_TEMPLATES_ROOT": str(root / "storage" / "integration" / "templates"),
        "INTEGRATION_PPT_ROOT": str(root / "storage" / "integration" / "ppt"),
    }
    provider_keys = {key for key in os.environ if key.startswith(("DEEPSEEK_", "OPENAI_", "OPENCODE_", "LLM_")) or key.endswith("_API_KEY")}
    config._mat_original_environment = {key: os.environ.get(key) for key in set(values) | provider_keys}
    for key in provider_keys:
        os.environ.pop(key, None)
    os.environ.update(values)


def pytest_unconfigure(config):
    for key, previous in getattr(config, "_mat_original_environment", {}).items():
        if previous is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = previous
    sandbox = getattr(config, "_mat_import_sandbox", None)
    if sandbox:
        # Windows can keep SQLite handles alive until interpreter shutdown.
        try:
            sandbox.cleanup()
        except PermissionError:
            pass


@pytest.fixture(autouse=True)
def _no_external_test_connections(monkeypatch):
    connect = socket.socket.connect

    def isolated_connect(sock, address):
        if isinstance(address, tuple) and address[0] not in {"127.0.0.1", "::1", "localhost"}:
            raise AssertionError("Backend regression tests must not contact external services")
        return connect(sock, address)

    monkeypatch.setattr(socket.socket, "connect", isolated_connect)
