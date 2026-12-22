"""Runtime configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _env_str(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw.strip())
    except ValueError as exc:
        raise ValueError(f"{name} must be a number, got {raw!r}") from exc


def _env_path(name: str, default: Path) -> Path:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return Path(raw.strip()).expanduser().resolve()


def _env_set(name: str) -> frozenset[str]:
    raw = os.environ.get(name, "")
    return frozenset(item.strip() for item in raw.split(",") if item.strip())


@dataclass(frozen=True)
class Settings:
    """Immutable server settings."""

    host: str = "0.0.0.0"
    port: int = 8080
    token: str | None = None
    read_only: bool = False
    allowed_modules: frozenset[str] = frozenset()
    inventory: Path = Path("inventory.ini")
    playbook_dir: Path = Path("playbooks")
    command_timeout: float = 60.0
    ping_timeout: float = 30.0
    playbook_timeout: float = 600.0
    max_timeout: float = 1800.0
    max_output_chars: int = 200_000
    log_level: str = "INFO"

    @classmethod
    def from_env(cls) -> "Settings":
        cwd = Path.cwd()
        token = _env_str("ANSIBLE_MCP_TOKEN") or None
        return cls(
            host=_env_str("ANSIBLE_MCP_HOST", "0.0.0.0") or "0.0.0.0",
            port=_env_int("ANSIBLE_MCP_PORT", 8080),
            token=token,
            read_only=_env_bool("ANSIBLE_MCP_READ_ONLY", False),
            allowed_modules=_env_set("ANSIBLE_MCP_ALLOWED_MODULES"),
            inventory=_env_path("ANSIBLE_MCP_INVENTORY", (cwd / "inventory.ini").resolve()),
            playbook_dir=_env_path("ANSIBLE_MCP_PLAYBOOK_DIR", (cwd / "playbooks").resolve()),
            command_timeout=_env_float("ANSIBLE_MCP_COMMAND_TIMEOUT", 60.0),
            ping_timeout=_env_float("ANSIBLE_MCP_PING_TIMEOUT", 30.0),
            playbook_timeout=_env_float("ANSIBLE_MCP_PLAYBOOK_TIMEOUT", 600.0),
            max_timeout=_env_float("ANSIBLE_MCP_MAX_TIMEOUT", 1800.0),
            max_output_chars=_env_int("ANSIBLE_MCP_MAX_OUTPUT_CHARS", 200_000),
            log_level=(_env_str("ANSIBLE_MCP_LOG_LEVEL", "INFO") or "INFO").upper(),
        )
