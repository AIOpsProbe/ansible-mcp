"""Safety guards: authentication, read-only mode, module allowlist, path checks."""

from __future__ import annotations

import hmac
import re
from collections.abc import Mapping
from pathlib import Path

from .config import Settings

PLAYBOOK_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}\.(yml|yaml)$")


class GuardError(Exception):
    """Raised when a request violates a safety rule."""


def extract_token(headers: Mapping[str, str]) -> str | None:
    """Return the token supplied via Authorization: Bearer or X-API-Key."""
    auth = headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        token = auth[7:].strip()
        if token:
            return token
    api_key = headers.get("x-api-key", "").strip()
    return api_key or None


def token_matches(settings: Settings, headers: Mapping[str, str]) -> bool:
    """Check request credentials. An unset token disables authentication."""
    if not settings.token:
        return True
    supplied = extract_token(headers)
    if not supplied:
        return False
    return hmac.compare_digest(supplied, settings.token)


def require_writable(settings: Settings, action: str) -> None:
    if settings.read_only:
        raise GuardError(
            f"server is read-only (ANSIBLE_MCP_READ_ONLY=1); {action} is disabled"
        )


def ensure_module_allowed(settings: Settings, module: str) -> str:
    module = module.strip()
    if not module:
        raise GuardError("module must not be empty")
    if settings.allowed_modules and module not in settings.allowed_modules:
        allowed = ", ".join(sorted(settings.allowed_modules))
        raise GuardError(
            f"module {module!r} is not allowed; allowed modules: {allowed}"
        )
    return module


def resolve_inventory(settings: Settings, inventory: str | None) -> Path:
    """Resolve the inventory path and verify it exists."""
    if inventory is None or not inventory.strip():
        path = settings.inventory
    else:
        path = Path(inventory.strip()).expanduser()
        if not path.is_absolute():
            path = Path.cwd() / path
    path = path.resolve()
    if not path.exists():
        raise GuardError(f"inventory path does not exist: {path}")
    return path


def validate_playbook_name(file_name: str) -> str:
    """Only plain .yml/.yaml file names are accepted, never paths."""
    name = file_name.strip()
    if not name:
        raise GuardError("file_name must not be empty")
    if "/" in name or "\\" in name or name in {".", ".."} or "\x00" in name:
        raise GuardError(
            "playbook file_name must be a plain file name without directory separators"
        )
    if not PLAYBOOK_NAME_RE.match(name):
        raise GuardError(
            "playbook file_name must match ^[A-Za-z0-9][A-Za-z0-9._-]*\\.(yml|yaml)$"
        )
    return name


def resolve_playbook(settings: Settings, file_name: str, *, must_exist: bool) -> Path:
    """Resolve a playbook inside the configured playbook directory.

    The resolved path must stay inside that directory, so `..`, absolute paths
    and symlinks pointing outside are all rejected.
    """
    name = validate_playbook_name(file_name)
    base = settings.playbook_dir.resolve()
    path = (base / name).resolve()
    if path.parent != base:
        raise GuardError("playbook path escapes the playbook directory")
    if must_exist and not path.is_file():
        raise GuardError(f"playbook not found: {name} (looked in {base})")
    return path
