"""Asynchronous subprocess execution for Ansible command line tools.

Every invocation runs in its own process group so that a timeout or a cancelled
request can terminate ansible and all ssh children it spawned.
"""

from __future__ import annotations

import asyncio
import os
import signal
import time
from dataclasses import dataclass
from pathlib import Path

# Environment defaults applied to every ansible invocation. Without these the
# CLI may prompt for host key confirmation or emit ANSI escapes that break JSON
# parsing of `ansible-inventory --list`.
DEFAULT_ENV: dict[str, str] = {
    "ANSIBLE_HOST_KEY_CHECKING": "False",
    "ANSIBLE_FORCE_COLOR": "0",
    "ANSIBLE_NOCOLOR": "1",
    "ANSIBLE_RETRY_FILES_ENABLED": "False",
    "PYTHONUNBUFFERED": "1",
}


class ExecutorError(Exception):
    """Raised when a command cannot be started at all."""


@dataclass
class CommandResult:
    argv: list[str]
    exit_code: int | None
    stdout: str
    stderr: str
    timed_out: bool
    duration_ms: int
    truncated: bool

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out

    def to_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "ok": self.ok,
            "exit_code": self.exit_code,
            "timed_out": self.timed_out,
            "duration_ms": self.duration_ms,
            "truncated": self.truncated,
            "stdout": self.stdout,
            "stderr": self.stderr,
        }
        if self.timed_out:
            payload["error"] = "command timed out and was terminated"
        return payload


class Executor:
    """Runs ansible binaries without a shell and enforces a wall-clock timeout."""

    def __init__(self, *, max_output_chars: int = 200_000, cwd: Path | None = None) -> None:
        self._max_output_chars = max_output_chars
        self._cwd = cwd

    async def run(self, argv: list[str], *, timeout: float) -> CommandResult:
        env = os.environ.copy()
        env.update(DEFAULT_ENV)

        started = time.monotonic()
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                cwd=str(self._cwd) if self._cwd else None,
                start_new_session=True,
            )
        except FileNotFoundError as exc:
            raise ExecutorError(
                f"executable not found: {argv[0]!r} (is ansible installed and on PATH?)"
            ) from exc
        except OSError as exc:
            raise ExecutorError(f"failed to start {argv[0]!r}: {exc}") from exc

        timed_out = False
        communicate = asyncio.create_task(proc.communicate())
        try:
            try:
                stdout_b, stderr_b = await asyncio.wait_for(
                    asyncio.shield(communicate), timeout=timeout
                )
            except asyncio.TimeoutError:
                timed_out = True
                await self._terminate(proc)
                try:
                    stdout_b, stderr_b = await asyncio.wait_for(communicate, timeout=5)
                except asyncio.TimeoutError:
                    communicate.cancel()
                    stdout_b, stderr_b = b"", b""
        except asyncio.CancelledError:
            await self._terminate(proc)
            communicate.cancel()
            raise

        duration_ms = int((time.monotonic() - started) * 1000)
        stdout, out_truncated = self._decode(stdout_b)
        stderr, err_truncated = self._decode(stderr_b)
        return CommandResult(
            argv=list(argv),
            exit_code=proc.returncode,
            stdout=stdout,
            stderr=stderr,
            timed_out=timed_out,
            duration_ms=duration_ms,
            truncated=out_truncated or err_truncated,
        )

    async def _terminate(self, proc: asyncio.subprocess.Process) -> None:
        if proc.returncode is not None:
            return
        self._signal_group(proc.pid, signal.SIGTERM)
        try:
            await asyncio.wait_for(proc.wait(), timeout=2)
            return
        except asyncio.TimeoutError:
            pass
        self._signal_group(proc.pid, signal.SIGKILL)
        try:
            await asyncio.wait_for(proc.wait(), timeout=2)
        except asyncio.TimeoutError:
            pass

    @staticmethod
    def _signal_group(pid: int, sig: signal.Signals) -> None:
        try:
            os.killpg(pid, sig)
        except (ProcessLookupError, PermissionError):
            try:
                os.kill(pid, sig)
            except ProcessLookupError:
                pass

    def _decode(self, data: bytes) -> tuple[str, bool]:
        text = data.decode("utf-8", errors="replace")
        if len(text) > self._max_output_chars:
            return text[: self._max_output_chars] + "\n...[output truncated]", True
        return text, False
