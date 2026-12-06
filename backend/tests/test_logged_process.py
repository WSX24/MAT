"""Actual local child processes on the Selector loop used by Windows reload."""
import asyncio
from contextlib import contextmanager
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest


@contextmanager
def selector_loop():
    loop = asyncio.SelectorEventLoop()
    try:
        yield loop
    finally:
        pending = asyncio.all_tasks(loop)
        for task in pending:
            task.cancel()
        if pending:
            loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
        loop.run_until_complete(loop.shutdown_asyncgens())
        loop.run_until_complete(loop.shutdown_default_executor())
        loop.close()


def process_alive(pid):
    if os.name == "nt":
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        try:
            status = ctypes.c_ulong()
            return bool(kernel.GetExitCodeProcess(handle, ctypes.byref(status))) and status.value == 259
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        # A terminated orphan may remain briefly as a zombie on Linux.
        stat = Path(f"/proc/{pid}/stat")
        return not (stat.exists() and stat.read_text().split()[2] == "Z")
    except ProcessLookupError:
        return False


def cleanup_owned_tree(pid):
    """Emergency test cleanup: only PIDs created by this test are accepted."""
    if not process_alive(pid):
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    else:
        os.kill(pid, 9)


def options(tmp_path, timeout=10):
    return {
        "cwd": tmp_path,
        "env": {**os.environ, "PYTHONIOENCODING": "utf-8", "PRIVATE_TEST_SECRET": "test-only-never-log-environment"},
        "stdout_path": tmp_path / "pipeline.log",
        "diagnostics_path": tmp_path / "process-diagnostics.json",
        "timeout": timeout,
    }


def test_selector_loop_starts_real_python_and_captures_both_output_streams(tmp_path):
    from backend.app.processes import run_logged_process
    config = options(tmp_path)
    code = "import os,sys; print('selector-child:'+str(os.getpid()),flush=True); print('child-stderr',file=sys.stderr,flush=True)"
    with selector_loop() as loop:
        result = loop.run_until_complete(run_logged_process([sys.executable, "-u", "-c", code], **config))
    assert result == 0
    output = config["stdout_path"].read_text(encoding="utf-8")
    assert "selector-child:" in output and "child-stderr" in output
    child_pid = int(output.split("selector-child:")[1].splitlines()[0])
    assert child_pid != os.getpid() and not process_alive(child_pid)
    assert config["diagnostics_path"].is_file()
    assert "test-only-never-log-environment" not in config["diagnostics_path"].read_text(encoding="utf-8")


def test_selector_loop_preserves_real_nonzero_exit_and_failure_output(tmp_path):
    from backend.app.processes import run_logged_process
    config = options(tmp_path)
    with selector_loop() as loop:
        result = loop.run_until_complete(run_logged_process([sys.executable, "-u", "-c", "import sys;print('controlled failure',flush=True);sys.exit(7)"], **config))
    assert result == 7
    assert "controlled failure" in config["stdout_path"].read_text(encoding="utf-8")
    assert config["diagnostics_path"].is_file()


@pytest.mark.parametrize("stop", ["timeout", "cancel"])
def test_selector_timeout_or_cancel_reaps_only_its_own_process_tree(tmp_path, stop):
    from backend.app.processes import ProcessExecutionError, run_logged_process
    pid_file = tmp_path / "owned-process-pids.json"
    code = (
        "import json,os,subprocess,sys,time;from pathlib import Path;"
        "child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(120)']);"
        f"Path({str(pid_file)!r}).write_text(json.dumps([os.getpid(),child.pid]));"
        "print('owned tree ready',flush=True);time.sleep(120)"
    )
    config = options(tmp_path, timeout=2.5 if stop == "timeout" else 30)
    # An independent process must survive cleanup of the helper-owned tree.
    sentinel = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(120)"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    pids = []

    async def exercise():
        task = asyncio.create_task(run_logged_process([sys.executable, "-u", "-c", code], **config))
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                recorded = json.loads(pid_file.read_text())
                if len(recorded) == 2:
                    pids.extend(recorded)
                    break
            except (FileNotFoundError, json.JSONDecodeError):
                pass
            if task.done():
                await task
                pytest.fail("Child exited before publishing its process tree")
            await asyncio.sleep(0.01)
        assert pids, "Test child did not start in time"
        assert len(pids) == 2 and all(process_alive(pid) for pid in pids)
        if stop == "cancel":
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            with pytest.raises(ProcessExecutionError) as failed:
                await task
            assert "timeout" in failed.value.stage

    try:
        with selector_loop() as loop:
            loop.run_until_complete(exercise())
        assert pids
        deadline = time.monotonic() + 5
        while any(process_alive(pid) for pid in pids) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert not any(process_alive(pid) for pid in pids), "Timed-out/cancelled render left an owned child running"
        assert sentinel.poll() is None, "Unrelated process was killed"
        assert "owned tree ready" in config["stdout_path"].read_text(encoding="utf-8")
        assert config["diagnostics_path"].is_file()
    finally:
        # Each PID comes from the controlled child above, never a process scan.
        if not pids and pid_file.exists():
            pids.extend(json.loads(pid_file.read_text()))
        for pid in pids:
            cleanup_owned_tree(pid)
        sentinel.terminate()
        sentinel.wait(timeout=10)


def test_selector_launch_error_keeps_diagnostics_even_without_pipeline_output(tmp_path):
    from backend.app.processes import ProcessExecutionError, run_logged_process
    config = options(tmp_path)
    with selector_loop() as loop, pytest.raises(ProcessExecutionError) as failed:
        loop.run_until_complete(run_logged_process([str(tmp_path / "missing-executable-for-test")], **config))
    assert failed.value.stage in {"start", "launch", "process_start", "process_launch"}
    assert config["diagnostics_path"].is_file()
    assert config["diagnostics_path"].read_text(encoding="utf-8").strip()
