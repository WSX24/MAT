"""每个用例一条临时课程库：任何测试都不许读开发者本机的真实库。

为什么必须有这份 conftest：课堂的模型配置现在是「库 > env > 内置默认」，
只要某个用例没把 CLASSROOM_DB 指到 tmp，它就会读到你本机真库里那套服务商，
于是"env 决定 provider"这类断言会在别人设过默认之后莫名其妙地红 ——
实测过一次：本机把 deepseek 设为默认后，9 个用例集体失败在
"assert deepseek-flash == deepseek-chat" 这种地方。

旧代码不读库，所以这个坑一直藏着。隔离做成**默认行为**，而不是逐条用例自觉。
用例里再 monkeypatch.setenv("CLASSROOM_DB", …) 会覆盖这里（后设者生效），
所以需要自备库的用例照旧。
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolated_classroom_db(tmp_path, monkeypatch, request):
    """每个用例一条全新的 sqlite（tmp_path 下），跑完即弃。"""
    monkeypatch.setenv("CLASSROOM_DB", str(tmp_path / "classroom.sqlite"))
    monkeypatch.setenv("PPT_AGENT_ENV_FILE", str(tmp_path / "test.env"))
    monkeypatch.setenv("DSH_ENV_FILE", str(tmp_path / "test.env"))
    runtime = tmp_path / "runtime"
    for variable, target in {
        "MAT_STORAGE_PATH": runtime,
        "CLASSROOM_RUNTIME_ROOT": runtime / "classroom",
        "CLASSROOM_DECKS_ROOT": runtime / "classroom" / "decks",
        "TEACHING_FLOW_RUNS_ROOT": runtime / "teaching_flow" / "runs",
        "TEACHING_FLOW_STATE_ROOT": runtime / "teaching_flow" / "state",
        "TEACHING_FLOW_WORK_ROOT": runtime / "teaching_flow" / "work",
        "PPT_AGENT_RUNS_ROOT": runtime / "ppt_agent" / "runs",
    }.items():
        monkeypatch.setenv(variable, str(target))
    from backend.modules.teaching_flow.classroom import config
    from backend.modules.teaching_flow.classroom.deck import store
    from backend.modules.teaching_flow.classroom.app import deps
    monkeypatch.setattr(config, "ROOT", runtime / "classroom")
    monkeypatch.setattr(store, "DECKS_DIR", runtime / "classroom" / "decks")
    monkeypatch.setattr(deps, "STATE_ROOT", runtime / "teaching_flow" / "state")
    monkeypatch.setattr(deps, "RUNS_ROOT", runtime / "teaching_flow" / "runs")
    if "real_deck_id" in Path(request.module.__file__).read_text(encoding="utf-8"):
        source = Path(__file__).resolve().parents[1] / "fixtures" / "classroom" / "decks"
        shutil.copytree(source, store.DECKS_DIR)
