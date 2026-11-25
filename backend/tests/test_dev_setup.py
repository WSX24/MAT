"""Exercise real setup commands in an isolated, dependency-free checkout."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell Windows launcher")
def test_first_setup_and_repeat_preserve_configuration_and_data(tmp_path):
    source = Path(__file__).resolve().parents[2]
    root = tmp_path / "MAT with spaces"
    # Only dependency manifests are reduced; script/interpreter/pip/npm/venv are real.
    for relative in ("setup.ps1", "scripts/dev-common.ps1", "backend/tools/dev_environment.py",
                     "backend/modules/paths.py", "backend/app/config.py"):
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / relative, target)
    (root / "backend/requirements.txt").write_text("# empty test runtime\n")
    (root / "backend/requirements-dev.txt").write_text("# empty test dev dependencies\n")
    (root / "backend/.env.example").write_text("MAT_RETRIEVAL_ENABLED=false\nDEEPSEEK_API_KEY=\n")
    vendor = root / "ppt-master/skills/ppt-master"
    (vendor / "scripts").mkdir(parents=True)
    (vendor / "scripts/svg_to_pptx.py").write_text("# existing vendor fixture\n")
    (vendor / "requirements.txt").write_text("# empty test vendor dependencies\n")
    frontend = root / "frontend"
    frontend.mkdir()
    (frontend / "package.json").write_text(json.dumps({"name": "mat-bootstrap-fixture", "version": "1.0.0"}))
    (frontend / "package-lock.json").write_text(json.dumps({"name": "mat-bootstrap-fixture", "version": "1.0.0",
        "lockfileVersion": 3, "requires": True,
        "packages": {"": {"name": "mat-bootstrap-fixture", "version": "1.0.0"}}}))
    environment = {key: value for key, value in os.environ.items()
                   if not key.startswith(("MAT_", "DSH_", "PPT_AGENT_", "DEEPSEEK_"))}
    environment["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    command = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
               str(root / "setup.ps1"), "-Python", sys.executable, "-SkipModelDownload"]
    def run():
        result = subprocess.run(command, cwd=tmp_path, env=environment, capture_output=True, timeout=90)
        assert result.returncode == 0, (result.stdout + result.stderr).decode("utf-8", errors="replace")
        assert b"Setup finished" in result.stdout
    run()
    assert (root / ".venv/Scripts/python.exe").is_file()
    config = root / "backend/.env"
    assert config.read_text().startswith("MAT_RETRIEVAL_ENABLED=false")
    config.write_text("MAT_RETRIEVAL_ENABLED=false\nDEEPSEEK_API_KEY=keep-this-local-value\n")
    data = root / "backend/data/mat.sqlite"
    data.parent.mkdir()
    data.write_bytes(b"do not touch existing user data")
    venv_before = (root / ".venv/pyvenv.cfg").stat().st_mtime_ns
    run()
    assert config.read_text().endswith("DEEPSEEK_API_KEY=keep-this-local-value\n")
    assert data.read_bytes() == b"do not touch existing user data"
    assert (root / ".venv/pyvenv.cfg").stat().st_mtime_ns == venv_before
    assert (vendor / "scripts/svg_to_pptx.py").read_text() == "# existing vendor fixture\n"
