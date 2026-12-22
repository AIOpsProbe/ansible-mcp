from __future__ import annotations

import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from ansible_mcp.config import Settings  # noqa: E402
from ansible_mcp.executor import CommandResult  # noqa: E402


class FakeExecutor:
    """Records invocations and returns queued results or raises queued errors."""

    def __init__(self, results: list | None = None) -> None:
        self.calls: list[tuple[list[str], float]] = []
        self._results = list(results or [])

    async def run(self, argv: list[str], *, timeout: float) -> CommandResult:
        self.calls.append((list(argv), timeout))
        if not self._results:
            return CommandResult(
                argv=list(argv),
                exit_code=0,
                stdout="",
                stderr="",
                timed_out=False,
                duration_ms=1,
                truncated=False,
            )
        item = self._results.pop(0)
        if isinstance(item, BaseException):
            raise item
        if callable(item):
            return item(argv, timeout)
        return item


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    inventory = tmp_path / "inventory.ini"
    inventory.write_text(
        "[all]\nlocalhost ansible_connection=local\n",
        encoding="utf-8",
    )
    return Settings(
        inventory=inventory,
        playbook_dir=tmp_path / "playbooks",
        token=None,
    )


@pytest.fixture
def make_settings(tmp_path: Path):
    def factory(**overrides) -> Settings:
        base = dict(
            inventory=tmp_path / "inventory.ini",
            playbook_dir=tmp_path / "playbooks",
            token=None,
        )
        base.update(overrides)
        if not base["inventory"].exists():
            base["inventory"].parent.mkdir(parents=True, exist_ok=True)
            base["inventory"].write_text("[all]\nlocalhost\n", encoding="utf-8")
        return Settings(**base)

    return factory
