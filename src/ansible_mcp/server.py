"""ASGI application assembly: FastMCP server, auth middleware, health check."""

from __future__ import annotations

import hmac
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from .config import Settings
from .executor import Executor
from .guards import extract_token
from .tools import Toolset

INSTRUCTIONS = (
    "Ansible control plane exposed over MCP. Use list_inventory to discover groups "
    "and hosts, ping_hosts to verify connectivity, run_ad_hoc for one-off module "
    "execution, and save_playbook -> check_playbook -> run_playbook for multi-step "
    "changes. Start with read-only calls; mutating calls must be confirmed with the "
    "operator first."
)


class BearerTokenMiddleware:
    """Rejects requests without a valid token. /healthz stays public."""

    def __init__(self, app: ASGIApp, *, token: str) -> None:
        self.app = app
        self.token = token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path") == "/healthz":
            await self.app(scope, receive, send)
            return
        supplied = extract_token(Headers(scope=scope))
        if not supplied or not hmac.compare_digest(supplied, self.token):
            response = JSONResponse(
                {"error": "unauthorized"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


def create_app(settings: Settings, *, executor: Executor | None = None) -> Any:
    """Build the Starlette application serving the MCP endpoint at /mcp."""
    mcp = FastMCP(
        "ansible-mcp-server",
        instructions=INSTRUCTIONS,
        streamable_http_path="/mcp",
        # The service is protected by its own token and commonly reached by IP,
        # so the SDK's localhost-only DNS rebinding guard is disabled.
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=False
        ),
    )

    toolset = Toolset(
        settings,
        executor or Executor(max_output_chars=settings.max_output_chars),
    )
    toolset.register(mcp)

    @mcp.custom_route("/healthz", methods=["GET"])
    async def healthz(_request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    app = mcp.streamable_http_app()
    if settings.token:
        app.add_middleware(BearerTokenMiddleware, token=settings.token)
    return app
