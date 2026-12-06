"""Logged child processes that also work with Windows' Selector event loop."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import re
import signal
import subprocess
from typing import Mapping, Sequence

log = logging.getLogger(__name__)


class ProcessExecutionError(RuntimeError):
    """A stable internal failure stage and a safe, actionable API explanation."""

    def __init__(self, stage: str, public_message: str):
        self.stage = stage
        self.public_message = public_message
        super().__init__(public_message)


def _redact(text: str, env: Mapping[str, str] | None = None) -> str:
    for name, value in (env or os.environ).items():
        if value and len(value) >= 4 and re.search(r"key|token|secret|password|credential", name, re.I):
            text = text.replace(value, "<redacted>")
            text = text.replace(json.dumps(value, ensure_ascii=False)[1:-1], "<redacted>")
    text = re.sub(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]+", r"\1<redacted>", text)
    return text


def record_diagnostic(path: Path, event: str, *, env: Mapping[str, str] | None = None, **fields) -> None:
    """Append redacted JSONL; never include command arguments or environment dumps."""
    entry = {"at": datetime.now(timezone.utc).isoformat(), "event": event, **fields}
    serialized = _redact(json.dumps(entry, ensure_ascii=False, default=str), env)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            stream.write(serialized + "\n")
    except OSError:
        log.error("Could not write private process diagnostics: event=%s", event)


def _stop_process_tree(process: subprocess.Popen) -> None:
    """Stop only this invocation's tree; no shell or asyncio subprocess support."""
    if os.name == "nt":
        if process.poll() is None:
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, timeout=15, check=False,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            except (OSError, subprocess.TimeoutExpired):
                pass
            if process.poll() is None:
                process.kill()
    else:
        # start_new_session=True creates a dedicated group, including children.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


async def run_logged_process(
    command: Sequence[str], *, cwd: Path, env: Mapping[str, str], stdout_path: Path,
    diagnostics_path: Path, timeout: float,
) -> int:
    """Run without an asyncio subprocess transport and stream output to a private file.

    Returns the exit code, including nonzero codes. Startup/wait/timeout failures
    raise ProcessExecutionError; cancellation terminates the tree then propagates.
    Popen runs before the first suspension so cancellation cannot orphan a launch
    still running in an untracked worker thread.
    """
    record_diagnostic(diagnostics_path, "process_starting", env=env,
                      executable=Path(command[0]).name if command else "",
                      loop=type(asyncio.get_running_loop()).__name__)
    try:
        stdout_path.parent.mkdir(parents=True, exist_ok=True)
        output = stdout_path.open("wb")
    except OSError as error:
        record_diagnostic(diagnostics_path, "process_log_open_failed", env=env,
                          exception=type(error).__name__, detail=str(error))
        raise ProcessExecutionError("process_log", "无法创建课件生成日志，请检查存储空间与目录权限后重试") from error

    with output:
        try:
            process = subprocess.Popen(
                list(command), cwd=str(cwd), env=dict(env), stdin=subprocess.DEVNULL,
                stdout=output, stderr=subprocess.STDOUT,
                creationflags=(subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW)
                if os.name == "nt" else 0,
                start_new_session=os.name != "nt",
            )
        except Exception as error:
            record_diagnostic(diagnostics_path, "process_start_failed", env=env,
                              exception=type(error).__name__, detail=str(error))
            raise ProcessExecutionError("process_start", "课件生成引擎未能启动，请重启后端后重试；持续失败请联系维护者检查启动诊断") from error

        record_diagnostic(diagnostics_path, "process_started", env=env, pid=process.pid)
        waiter = asyncio.create_task(asyncio.to_thread(process.wait))

        async def stop(reason: str) -> None:
            record_diagnostic(diagnostics_path, "process_stopping", env=env, pid=process.pid, reason=reason)
            cleanup = asyncio.create_task(asyncio.to_thread(_stop_process_tree, process))
            await asyncio.shield(cleanup)
            await asyncio.shield(waiter)
            record_diagnostic(diagnostics_path, "process_stopped", env=env,
                              pid=process.pid, reason=reason, returncode=process.returncode)

        try:
            returncode = await asyncio.wait_for(asyncio.shield(waiter), timeout=timeout)
        except asyncio.TimeoutError as error:
            await stop("timeout")
            raise ProcessExecutionError("process_timeout", "课件生成超过限定时间，已停止本次任务；请重试本小节") from error
        except asyncio.CancelledError:
            await stop("cancelled")
            raise
        except Exception as error:
            await stop("wait_failed")
            record_diagnostic(diagnostics_path, "process_wait_failed", env=env,
                              exception=type(error).__name__, detail=str(error))
            raise ProcessExecutionError("process_wait", "后端无法继续监控课件生成，已停止本次任务；请重启服务后重试") from error
        record_diagnostic(diagnostics_path, "process_exited", env=env,
                          pid=process.pid, returncode=returncode)
        return returncode
