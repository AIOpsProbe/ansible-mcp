"""Inventory post-processing: structure summaries and secret redaction."""

from __future__ import annotations

from typing import Any

# Substrings that mark a variable as secret. Values are replaced with "***"
# before the inventory is returned to the model.
SENSITIVE_MARKERS = (
    "password",
    "passwd",
    "secret",
    "token",
    "vault_pass",
    "private_key",
)


def is_sensitive_key(key: str) -> bool:
    lowered = key.strip().lower()
    if not lowered:
        return False
    # Paths and file names are configuration, not secrets.
    if lowered.endswith(("_file", "_path", "_dir")):
        return False
    if lowered.endswith("_pass"):
        return True
    return any(marker in lowered for marker in SENSITIVE_MARKERS)


def redact(value: Any, key: str = "") -> Any:
    """Recursively replace sensitive values with '***'."""
    if key and is_sensitive_key(key):
        return "***"
    if isinstance(value, dict):
        return {k: redact(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(item, key) for item in value]
    return value


def summarize_inventory(
    raw: dict[str, Any], *, include_vars: bool = True
) -> dict[str, Any]:
    """Turn `ansible-inventory --list` output into a compact summary."""
    groups: dict[str, Any] = {}
    for name, data in raw.items():
        if name == "_meta" or not isinstance(data, dict):
            continue
        entry: dict[str, Any] = {"hosts": sorted(data.get("hosts") or [])}
        children = data.get("children")
        if children:
            entry["children"] = sorted(children)
        if include_vars and data.get("vars"):
            entry["vars"] = redact(data["vars"])
        groups[name] = entry

    result: dict[str, Any] = {"groups": groups}
    if include_vars:
        meta = raw.get("_meta")
        hostvars = meta.get("hostvars") if isinstance(meta, dict) else None
        result["hostvars"] = redact(hostvars or {})
    return result
