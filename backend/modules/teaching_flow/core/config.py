# -*- coding: utf-8 -*-
"""路径常量与环境变量加载。

只做一件事：把「仓库里那几个目录」的相对位置固定下来，
其余模块一律从这里 import，避免到处写 ``../../``。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from backend.modules import paths

HERE = paths.TEACHING_FLOW_SOURCE
ROOT = paths.REPO_ROOT                                 # 自建Agent/
PROMPT_LIB_DIR = paths.PROMPT_TEMPLATE_SOURCE           # 模板源（不改动）
PPT_AGENT_DIR = paths.PPT_AGENT_SOURCE                 # 产片引擎（不改动）
PACK_DIR = HERE / "promptpack"                     # 本链路自有模板（course_map）
FIXTURES_DIR = HERE / "fixtures"                   # --mock 用的假 LLM 回复
RUNS_DIR = paths.flow_runs_root()                           # 每次运行的产物
STATE_DIR = paths.flow_state_root()                         # 跨运行状态（progress.json）


for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def load_env_file(path: Path | None = None) -> None:
    """Load backend/.env, with nonempty process values taking precedence."""
    paths.load_backend_env(path)


def api_config() -> tuple[str, str, str]:
    """返回 (api_key, base_url, model)。"""
    load_env_file()
    key = os.getenv("DEEPSEEK_API_KEY") or os.getenv("OPENAI_API_KEY") or ""
    base_url = os.getenv("DEEPSEEK_BASE_URL") or "https://api.deepseek.com/v1"
    model = os.getenv("DEEPSEEK_MODEL") or "deepseek-chat"
    return key, base_url, model
