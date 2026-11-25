"""Launcher preflight must remain usable before dependency installation."""
import json
from backend.tools import dev_environment as dev


def test_model_requires_complete_matching_download(tmp_path):
    manifest = tmp_path / "mat-model.json"
    manifest.write_text(json.dumps({"model": "example", "revision": "pinned"}))
    assert not dev.model_ready(tmp_path, "example", "pinned")
    for name in ("config.json", "modules.json", "tokenizer.json", "tokenizer_config.json",
                 "1_Pooling/config.json", "model.safetensors"):
        target = tmp_path / name
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(b"fixture")
    assert dev.model_ready(tmp_path, "example", "pinned")
    assert not dev.model_ready(tmp_path, "example", "different")
    (tmp_path / "model.safetensors").write_bytes(b"")
    assert not dev.model_ready(tmp_path, "example", "pinned")
    manifest.write_text("invalid json")
    assert not dev.model_ready(tmp_path, "example", "pinned")


def test_preflight_is_read_only_and_never_returns_keys(tmp_path, monkeypatch):
    env_file = tmp_path / "private.env"
    env_file.write_text("DEEPSEEK_API_KEY=test-secret-must-not-escape\nMAT_RETRIEVAL_ENABLED=false\n")
    monkeypatch.setenv("PPT_AGENT_ENV_FILE", str(env_file))
    monkeypatch.delenv("DSH_ENV_FILE", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setenv("MAT_STORAGE_PATH", str(tmp_path / "storage"))
    monkeypatch.setenv("MAT_TEACHING_OFFLINE", "false")
    monkeypatch.delenv("MAT_RETRIEVAL_ENABLED", raising=False)
    # Register restoration for keys populated by dotenv.
    monkeypatch.setenv("DEEPSEEK_API_KEY", "")
    monkeypatch.setenv("MAT_RETRIEVAL_ENABLED", "")
    before = list(tmp_path.rglob("*"))
    state = dev.inspect_environment()
    assert state["api_key_configured"] is True
    assert state["retrieval_enabled"] is False
    assert state["model_ready"] is False
    assert "test-secret-must-not-escape" not in json.dumps(state)
    assert list(tmp_path.rglob("*")) == before
    assert env_file.read_text().startswith("DEEPSEEK_API_KEY=test-secret-must-not-escape")


def test_runtime_packages_can_be_checked_without_importing_them(tmp_path, monkeypatch):
    requirements = tmp_path / "requirements.txt"
    requirements.write_text("# comment\nuvicorn[standard]>=0.34,<1\nchromadb==1.5.9\n")
    def version(name):
        if name == "chromadb":
            raise dev.importlib.metadata.PackageNotFoundError(name)
        return "0.34"
    monkeypatch.setattr(dev.importlib.metadata, "version", version)
    assert dev.missing_packages(requirements) == ["chromadb"]
