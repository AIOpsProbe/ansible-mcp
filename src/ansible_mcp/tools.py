"""MCP tool implementations for the Ansible control plane."""

from __future__ import annotations

import json
import logging
from typing import Any

from .config import Settings
from .executor import CommandResult, Executor, ExecutorError
from .guards import (
    GuardError,
    ensure_module_allowed,
    require_writable,
    resolve_inventory,
    resolve_playbook,
)
from .inventory import summarize_inventory

audit_logger = logging.getLogger("ansible_mcp.audit")


def _dump(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _clamp_timeout(value: int | None, *, default: float, maximum: float) -> float:
    if value is None:
        return default
    return float(min(max(int(value), 1), maximum))


def _audit(tool: str, *, ok: bool, **fields: Any) -> None:
    details = " ".join(f"{key}={value!r}" for key, value in fields.items())
    audit_logger.info("tool=%s ok=%s %s", tool, ok, details)


class Toolset:
    """Tool methods bound to a Settings instance and an Executor."""

    def __init__(self, settings: Settings, executor: Executor) -> None:
        self.settings = settings
        self.executor = executor

    def register(self, mcp: Any) -> None:
        """Register all tools on a FastMCP server instance."""
        mcp.tool(
            name="ansible_version",
            description=(
                "Return the version of the Ansible control node (first line of "
                "`ansible --version`). Useful to confirm the server is healthy."
            ),
        )(self.ansible_version)

        mcp.tool(
            name="list_inventory",
            description=(
                "List inventory groups, their hosts and (optionally) host variables "
                "via `ansible-inventory --list`. Sensitive variables such as "
                "passwords, tokens and secrets are replaced with '***'. Pass "
                "include_vars=false for a compact group/host listing."
            ),
        )(self.list_inventory)

        mcp.tool(
            name="ping_hosts",
            description=(
                "Test SSH connectivity and Python availability on hosts matching an "
                "Ansible pattern (default 'all') using the `ping` module. Read-only."
            ),
        )(self.ping_hosts)

        mcp.tool(
            name="run_ad_hoc",
            description=(
                "Run an Ansible ad-hoc module against hosts matching a pattern, e.g. "
                "module='shell', args='uptime -p'. The module must be permitted by "
                "ANSIBLE_MCP_ALLOWED_MODULES when that allowlist is configured. "
                "Mutating; disabled in read-only mode. Confirm with the operator "
                "before running anything that changes a host."
            ),
        )(self.run_ad_hoc)

        mcp.tool(
            name="save_playbook",
            description=(
                "Save a YAML playbook into the server's playbooks directory. "
                "file_name must be a plain name ending in .yml or .yaml (no paths). "
                "Existing files are only replaced when overwrite=true. Mutating; "
                "disabled in read-only mode."
            ),
        )(self.save_playbook)

        mcp.tool(
            name="check_playbook",
            description=(
                "Syntax-check a saved playbook with `ansible-playbook --syntax-check`. "
                "Read-only; always run this before run_playbook."
            ),
        )(self.check_playbook)

        mcp.tool(
            name="run_playbook",
            description=(
                "Execute a saved playbook with `ansible-playbook` and return the "
                "aggregated output. extra_vars is an optional JSON object passed via "
                "--extra-vars. Mutating; disabled in read-only mode. Confirm with the "
                "operator before running."
            ),
        )(self.run_playbook)

    # ------------------------------------------------------------------ tools

    async def ansible_version(self) -> str:
        try:
            result = await self.executor.run(
                ["ansible", "--version"], timeout=self.settings.command_timeout
            )
        except ExecutorError as exc:
            return _dump({"ok": False, "error": str(exc)})

        first_line = (result.stdout.splitlines() or [""])[0]
        payload: dict[str, Any] = {"ok": result.ok, "version": first_line}
        if result.exit_code != 0:
            payload["exit_code"] = result.exit_code
            payload["stderr"] = result.stderr
        return _dump(payload)

    async def list_inventory(
        self, inventory: str | None = None, include_vars: bool = True
    ) -> str:
        try:
            inv_path = resolve_inventory(self.settings, inventory)
            result = await self.executor.run(
                ["ansible-inventory", "-i", str(inv_path), "--list"],
                timeout=self.settings.command_timeout,
            )
        except (GuardError, ExecutorError) as exc:
            _audit("list_inventory", ok=False, error=str(exc))
            return _dump({"ok": False, "error": str(exc)})

        if result.exit_code != 0:
            payload = result.to_payload()
            payload["inventory"] = str(inv_path)
            _audit(
                "list_inventory",
                ok=False,
                exit_code=result.exit_code,
                inventory=str(inv_path),
            )
            return _dump(payload)

        try:
            raw = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            _audit("list_inventory", ok=False, error="invalid json")
            return _dump(
                {
                    "ok": False,
                    "inventory": str(inv_path),
                    "error": f"failed to parse ansible-inventory output: {exc}",
                    "stdout": result.stdout[:2000],
                    "stderr": result.stderr,
                }
            )

        summary = summarize_inventory(raw, include_vars=include_vars)
        text = _dump({"ok": True, "inventory": str(inv_path), **summary})
        if len(text) > self.settings.max_output_chars:
            text = text[: self.settings.max_output_chars] + "\n...[output truncated]"
        _audit("list_inventory", ok=True, inventory=str(inv_path))
        return text

    async def ping_hosts(
        self, pattern: str = "all", inventory: str | None = None
    ) -> str:
        pattern = pattern.strip() or "all"
        try:
            inv_path = resolve_inventory(self.settings, inventory)
            result = await self.executor.run(
                ["ansible", pattern, "-i", str(inv_path), "-m", "ping"],
                timeout=self.settings.ping_timeout,
            )
        except (GuardError, ExecutorError) as exc:
            _audit("ping_hosts", ok=False, error=str(exc))
            return _dump({"ok": False, "error": str(exc)})

        _audit(
            "ping_hosts",
            ok=result.ok,
            pattern=pattern,
            exit_code=result.exit_code,
            duration_ms=result.duration_ms,
        )
        return _dump(result.to_payload())

    async def run_ad_hoc(
        self,
        pattern: str,
        module: str,
        args: str = "",
        inventory: str | None = None,
        timeout: int | None = None,
    ) -> str:
        try:
            require_writable(self.settings, "run_ad_hoc")
            module = ensure_module_allowed(self.settings, module)
            pattern = pattern.strip()
            if not pattern:
                raise GuardError("pattern must not be empty")
            inv_path = resolve_inventory(self.settings, inventory)
            effective_timeout = _clamp_timeout(
                timeout,
                default=self.settings.command_timeout,
                maximum=self.settings.max_timeout,
            )
            argv = ["ansible", pattern, "-i", str(inv_path), "-m", module]
            if args.strip():
                argv += ["-a", args]
            result = await self.executor.run(argv, timeout=effective_timeout)
        except (GuardError, ExecutorError) as exc:
            _audit("run_ad_hoc", ok=False, error=str(exc))
            return _dump({"ok": False, "error": str(exc)})

        _audit(
            "run_ad_hoc",
            ok=result.ok,
            pattern=pattern,
            module=module,
            exit_code=result.exit_code,
            duration_ms=result.duration_ms,
        )
        return _dump(result.to_payload())

    async def save_playbook(
        self, file_name: str, content: str, overwrite: bool = False
    ) -> str:
        try:
            require_writable(self.settings, "save_playbook")
            path = resolve_playbook(self.settings, file_name, must_exist=False)
            if path.exists() and not overwrite:
                raise GuardError(
                    f"playbook already exists: {path.name}; pass overwrite=true to replace it"
                )
            self.settings.playbook_dir.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        except GuardError as exc:
            _audit("save_playbook", ok=False, error=str(exc))
            return _dump({"ok": False, "error": str(exc)})
        except OSError as exc:
            _audit("save_playbook", ok=False, error=str(exc))
            return _dump({"ok": False, "error": f"failed to write playbook: {exc}"})

        payload = {
            "ok": True,
            "path": str(path),
            "bytes": len(content.encode("utf-8")),
        }
        _audit("save_playbook", ok=True, playbook=path.name, bytes=payload["bytes"])
        return _dump(payload)

    async def check_playbook(
        self, file_name: str, inventory: str | None = None
    ) -> str:
        try:
            path = resolve_playbook(self.settings, file_name, must_exist=True)
            inv_path = resolve_inventory(self.settings, inventory)
            result = await self.executor.run(
                ["ansible-playbook", "--syntax-check", "-i", str(inv_path), str(path)],
                timeout=self.settings.command_timeout,
            )
        except (GuardError, ExecutorError) as exc:
            _audit("check_playbook", ok=False, error=str(exc))
            return _dump({"ok": False, "error": str(exc)})

        _audit(
            "check_playbook",
            ok=result.ok,
            playbook=path.name,
            exit_code=result.exit_code,
            duration_ms=result.duration_ms,
        )
        return _dump(result.to_payload())

    async def run_playbook(
        self,
        file_name: str,
        inventory: str | None = None,
        extra_vars: dict[str, Any] | None = None,
        timeout: int | None = None,
    ) -> str:
        try:
            require_writable(self.settings, "run_playbook")
            path = resolve_playbook(self.settings, file_name, must_exist=True)
            inv_path = resolve_inventory(self.settings, inventory)
            effective_timeout = _clamp_timeout(
                timeout,
                default=self.settings.playbook_timeout,
                maximum=self.settings.max_timeout,
            )
            argv = ["ansible-playbook", "-i", str(inv_path), str(path)]
            if extra_vars:
                argv += [
                    "--extra-vars",
                    json.dumps(extra_vars, ensure_ascii=False),
                ]
            result = await self.executor.run(argv, timeout=effective_timeout)
        except (GuardError, ExecutorError) as exc:
            _audit("run_playbook", ok=False, error=str(exc))
            return _dump({"ok": False, "error": str(exc)})

        _audit(
            "run_playbook",
            ok=result.ok,
            playbook=path.name,
            exit_code=result.exit_code,
            duration_ms=result.duration_ms,
        )
        return _dump(result.to_payload())
