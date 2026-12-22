from __future__ import annotations

import sys
import time

import pytest

from ansible_mcp.executor import Executor, ExecutorError


async def test_run_success_and_env_injection():
    executor = Executor()
    result = await executor.run(
        [
            sys.executable,
            "-c",
            "import os; print(os.environ['ANSIBLE_HOST_KEY_CHECKING']); print(os.environ['ANSIBLE_NOCOLOR'])",
        ],
        timeout=10,
    )
    assert result.ok
    assert result.exit_code == 0
    assert result.timed_out is False
    assert result.stdout.splitlines() == ["False", "1"]


async def test_non_zero_exit_code():
    executor = Executor()
    result = await executor.run(
        [sys.executable, "-c", "import sys; sys.stderr.write('boom'); sys.exit(3)"],
        timeout=10,
    )
    assert not result.ok
    assert result.exit_code == 3
    assert "boom" in result.stderr


async def test_timeout_terminates_process():
    executor = Executor()
    started = time.monotonic()
    result = await executor.run(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        timeout=0.5,
    )
    elapsed = time.monotonic() - started
    assert result.timed_out is True
    assert not result.ok
    assert result.exit_code is not None
    assert elapsed < 10


async def test_missing_executable_raises():
    executor = Executor()
    with pytest.raises(ExecutorError, match="executable not found"):
        await executor.run(["/nonexistent/ansible-binary"], timeout=5)


async def test_output_truncation():
    executor = Executor(max_output_chars=20)
    result = await executor.run(
        [sys.executable, "-c", "print('x' * 200)"],
        timeout=10,
    )
    assert result.truncated is True
    assert "output truncated" in result.stdout
    assert len(result.stdout) < 200
