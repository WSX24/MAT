from pathlib import Path
from contextlib import closing
import sqlite3

import pytest

from backend.tools.finalize_layout import LayoutMigration, OLD_ROOTS, env_values


def test_layout_cleanup_preserves_data_and_rebases_only_history(tmp_path):
    for directory in ("ppt_agent", "teaching_flow", "prompt_template"):
        (tmp_path / "backend/modules" / directory).mkdir(parents=True)
    for directory in OLD_ROOTS:
        (tmp_path / directory).mkdir()
    original = "DEEPSEEK_API_KEY=test-only-key\nLLM_PROVIDER=deepseek\n"
    (tmp_path / "PPT-Agent/.env").write_text(original, encoding="utf-8")
    classroom = tmp_path / "TeachingFlow/classroom"
    classroom.mkdir()
    (classroom / ".env").write_text("LLM_PROVIDER=ollama\nPORT=8000\nTTS_ENABLED=1\n", encoding="utf-8")
    old_run = tmp_path / "TeachingFlow/runs/history"
    old_run.mkdir(parents=True)
    manifest = old_run / "manifest.json"
    old_text = '{"dir": "' + old_run.as_posix() + '"}'
    manifest.write_text(old_text, encoding="utf-8")
    state = tmp_path / "TeachingFlow/state"
    state.mkdir()
    with closing(sqlite3.connect(state / "classroom.sqlite")) as connection, connection:
        connection.execute("CREATE TABLE courses(id TEXT PRIMARY KEY,run_dir TEXT)")
        connection.execute("INSERT INTO courses VALUES('old-course',?)", (str(old_run),))
    accounts = tmp_path / "backend/data/mat.sqlite"
    accounts.parent.mkdir()
    accounts.write_bytes(b"authenticated-account-data-must-remain-identical")
    migration = LayoutMigration(tmp_path)
    result = migration.apply()
    assert len(result["archived_roots"]) == 4
    assert all(not (tmp_path / old).exists() for old in OLD_ROOTS)
    assert (migration.archive / "PPT-Agent/.env").read_text(encoding="utf-8") == original
    values = env_values((tmp_path / "backend/.env").read_text(encoding="utf-8"))
    assert values["DEEPSEEK_API_KEY"] == "test-only-key"
    assert values["LLM_PROVIDER"] == "deepseek" and values["TTS_ENABLED"] == "1"
    assert "PORT" not in values
    new_run = migration.storage / "teaching_flow/runs/history"
    assert new_run.as_posix() in (new_run / "manifest.json").read_text(encoding="utf-8")
    assert (migration.archive / "path-backups/teaching_flow/runs/history/manifest.json").read_text(encoding="utf-8") == old_text
    with closing(sqlite3.connect(migration.storage / "teaching_flow/state/classroom.sqlite")) as connection:
        assert connection.execute("SELECT run_dir FROM courses").fetchone()[0] == str(new_run)
    with closing(sqlite3.connect(migration.archive / "classroom-before-path-rewrite.sqlite")) as connection:
        assert connection.execute("SELECT run_dir FROM courses").fetchone()[0] == str(old_run)
    assert accounts.read_bytes() == b"authenticated-account-data-must-remain-identical"
    assert migration.apply() == result


def test_cleanup_refuses_paths_outside_workspace(tmp_path):
    migration = LayoutMigration(tmp_path)
    with pytest.raises(ValueError, match="inside the repository"):
        migration.move(tmp_path / "source", tmp_path.parent / "outside")
    with pytest.raises(ValueError):
        migration.move(tmp_path, tmp_path / "backend")


def test_cleanup_never_overwrites_existing_destination(tmp_path):
    source, destination = tmp_path / "source.txt", tmp_path / "destination.txt"
    source.write_text("old data", encoding="utf-8")
    destination.write_text("new data", encoding="utf-8")
    with pytest.raises(FileExistsError):
        LayoutMigration(tmp_path).move(source, destination)
    assert source.read_text(encoding="utf-8") == "old data"
    assert destination.read_text(encoding="utf-8") == "new data"
