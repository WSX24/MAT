"""Generated lesson code must not restart a Windows development server."""
import importlib.util
from pathlib import Path

from uvicorn import Config
from uvicorn.supervisors.watchfilesreload import FileFilter

from backend.modules import paths


def test_reload_filter_watches_sources_and_excludes_runtime_and_scratch(tmp_path, monkeypatch):
    entry_file = paths.REPO_ROOT / "app.py"
    spec = importlib.util.spec_from_file_location("mat_reload_entry_test", entry_file)
    entry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(entry)
    backend = tmp_path / "backend"
    for name in ("app", "modules", "data", "tests", "tools"):
        (backend / name).mkdir(parents=True)
    for name in ("frontend", "docs", "ppt-master"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(paths, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(paths, "BACKEND_ROOT", backend)
    monkeypatch.setenv("MAT_STORAGE_PATH", str(backend / "storage"))

    # Exercise Uvicorn's real filter: its Windows supervisor may also watch cwd.
    config = Config("backend.app.main:app", reload=True, **entry._reload_settings())
    changed = FileFilter(config)
    assert changed(backend / "app" / "teaching.py")
    assert changed(backend / "modules" / "ppt_agent" / "pipeline.py")
    assert not changed(backend / "storage" / "jobs" / "one" / "plot.py")
    assert not changed(tmp_path / ".work" / "nested" / "verify_real_ppt.py")
    assert not changed(tmp_path / "ppt-master" / "projects" / "generated.py")
    assert not changed(backend / "tests" / "test_something.py")
