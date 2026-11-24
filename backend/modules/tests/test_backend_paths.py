"""Shared local configuration and storage roots, isolated from developer data."""
from pathlib import Path

import pytest

from backend.app.config import Settings
from backend.modules import paths


@pytest.fixture
def shared_config(tmp_path, monkeypatch):
    source = tmp_path / "backend.env"
    source.write_text("", encoding="utf-8")
    monkeypatch.setenv("PPT_AGENT_ENV_FILE", str(source))
    for key in ("DSH_ENV_FILE", "MAT_STORAGE_PATH", "MAT_DATABASE_PATH", "MAT_SECRET_KEY",
                "MAT_COOKIE_SECURE", "MAT_TRUSTED_ORIGINS", "MAT_TEACHING_OFFLINE",
                "TEACHING_FLOW_RUNS_ROOT", "TEACHING_FLOW_STATE_ROOT", "TEACHING_FLOW_WORK_ROOT",
                "CLASSROOM_RUNTIME_ROOT", "PPT_AGENT_RUNS_ROOT", "INTEGRATION_PPT_ROOT",
                "INTEGRATION_TEMPLATES_ROOT", "MAT_CONFIG_TEST_VALUE", "MAT_CONFIG_TEST_EMPTY"):
        monkeypatch.delenv(key, raising=False)
    return source


def test_shared_file_fills_missing_without_replacing_nonempty_process(shared_config, monkeypatch):
    shared_config.write_text("MAT_CONFIG_TEST_VALUE=file\nMAT_CONFIG_TEST_EMPTY=\n", encoding="utf-8")
    monkeypatch.setenv("MAT_CONFIG_TEST_VALUE", "process")
    paths.load_backend_env()
    import os
    assert os.environ["MAT_CONFIG_TEST_VALUE"] == "process"
    assert "MAT_CONFIG_TEST_EMPTY" not in os.environ
    monkeypatch.setenv("MAT_CONFIG_TEST_VALUE", "   ")
    paths.load_backend_env()
    assert os.environ["MAT_CONFIG_TEST_VALUE"] == "file"


def test_explicit_override_replaces_values_and_can_clear(shared_config, tmp_path, monkeypatch):
    shared_config.write_text("MAT_CONFIG_TEST_VALUE=shared\n", encoding="utf-8")
    override = tmp_path / "explicit.env"
    override.write_text("MAT_CONFIG_TEST_VALUE=explicit\nMAT_CONFIG_TEST_EMPTY=\n", encoding="utf-8")
    monkeypatch.setenv("MAT_CONFIG_TEST_VALUE", "process")
    monkeypatch.setenv("MAT_CONFIG_TEST_EMPTY", "previous")
    monkeypatch.setenv("DSH_ENV_FILE", str(override))
    paths.load_backend_env()
    import os
    assert os.environ["MAT_CONFIG_TEST_VALUE"] == "explicit"
    assert os.environ["MAT_CONFIG_TEST_EMPTY"] == ""


def test_storage_defaults_and_relative_override_are_cwd_independent(shared_config, tmp_path, monkeypatch):
    other = tmp_path / "unrelated-cwd"
    other.mkdir()
    (other / ".env").write_text("MAT_STORAGE_PATH=wrong-cwd\n", encoding="utf-8")
    monkeypatch.chdir(other)
    assert paths.storage_root() == paths.BACKEND_ROOT / "storage"
    monkeypatch.setenv("MAT_STORAGE_PATH", "relative-storage")
    storage = paths.REPO_ROOT / "relative-storage"
    assert paths.storage_root() == storage
    assert paths.flow_runs_root() == storage / "teaching_flow" / "runs"
    assert paths.flow_state_root() == storage / "teaching_flow" / "state"
    assert paths.flow_work_root() == storage / "teaching_flow" / "work"
    assert paths.classroom_root() == storage / "classroom"
    assert paths.ppt_runs_root() == storage / "ppt_agent" / "runs"
    assert paths.integration_templates_root() == storage / "integration" / "templates"
    assert paths.integration_ppt_root() == storage / "integration" / "ppt"
    monkeypatch.setenv("TEACHING_FLOW_RUNS_ROOT", str(tmp_path / "explicit-runs"))
    assert paths.flow_runs_root() == tmp_path / "explicit-runs"


def test_settings_load_mat_configuration_before_parsing(shared_config, tmp_path):
    storage = tmp_path / "storage"
    database = tmp_path / "accounts.sqlite"
    shared_config.write_text(
        f"MAT_STORAGE_PATH={storage}\nMAT_DATABASE_PATH={database}\n"
        "MAT_SECRET_KEY=isolated-test-secret-that-is-over-thirty-two-characters\n"
        "MAT_COOKIE_SECURE=true\nMAT_TEACHING_OFFLINE=true\n"
        "MAT_TRUSTED_ORIGINS=http://127.0.0.1:19001\n", encoding="utf-8")
    settings = Settings.from_environment()
    assert settings.database_path == database
    assert settings.storage_root == storage
    assert settings.cookie_secure and settings.teaching_offline
    assert settings.trusted_origins == ("http://127.0.0.1:19001",)
    assert settings.secret_key.startswith("isolated-test-secret")
    assert not database.exists()
