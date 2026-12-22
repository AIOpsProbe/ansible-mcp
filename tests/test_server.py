from __future__ import annotations

import json

from starlette.testclient import TestClient

from ansible_mcp.executor import CommandResult
from ansible_mcp.server import create_app

from conftest import FakeExecutor

EXPECTED_TOOLS = {
    "ansible_version",
    "list_inventory",
    "ping_hosts",
    "run_ad_hoc",
    "save_playbook",
    "check_playbook",
    "run_playbook",
}

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-03-26",
        "capabilities": {},
        "clientInfo": {"name": "pytest", "version": "0.1"},
    },
}


def _messages(response) -> list[dict]:
    content_type = response.headers.get("content-type", "")
    if "text/event-stream" in content_type:
        messages = []
        for block in response.text.split("\n\n"):
            data_lines = [
                line[5:].strip()
                for line in block.splitlines()
                if line.startswith("data:")
            ]
            if data_lines:
                messages.append(json.loads("\n".join(data_lines)))
        return messages
    return [response.json()]


def _post_rpc(client, headers, payload):
    return client.post("/mcp", json=payload, headers=headers)


def test_healthz_is_public(make_settings):
    app = create_app(make_settings(token="secret"))
    with TestClient(app) as client:
        response = client.get("/healthz")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}


def test_mcp_requires_token(make_settings):
    app = create_app(make_settings(token="secret"))
    headers = {"Accept": "application/json, text/event-stream"}
    with TestClient(app) as client:
        response = client.post("/mcp", json=INITIALIZE, headers=headers)
        assert response.status_code == 401
        assert response.headers.get("www-authenticate") == "Bearer"


def test_mcp_accepts_api_key_header(make_settings):
    app = create_app(make_settings(token="secret"))
    headers = {
        "Accept": "application/json, text/event-stream",
        "X-API-Key": "secret",
    }
    with TestClient(app) as client:
        response = client.post("/mcp", json=INITIALIZE, headers=headers)
        assert response.status_code == 200


def _initialize(client, headers):
    response = _post_rpc(client, headers, INITIALIZE)
    assert response.status_code == 200
    session_id = response.headers.get("mcp-session-id")
    assert session_id
    session_headers = dict(headers)
    session_headers["mcp-session-id"] = session_id
    session_headers["mcp-protocol-version"] = "2025-03-26"
    initialized = _post_rpc(
        client,
        session_headers,
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
    )
    assert initialized.status_code in (200, 202)
    return session_headers


def test_tools_list_exposes_documented_tools(make_settings):
    app = create_app(make_settings(token="secret"))
    headers = {
        "Accept": "application/json, text/event-stream",
        "Authorization": "Bearer secret",
    }
    with TestClient(app) as client:
        session_headers = _initialize(client, headers)
        response = _post_rpc(
            client,
            session_headers,
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        )
        assert response.status_code == 200
        payload = next(m for m in _messages(response) if m.get("id") == 2)
        tools = payload["result"]["tools"]
        assert {tool["name"] for tool in tools} == EXPECTED_TOOLS
        for tool in tools:
            assert len(tool.get("description", "")) > 30
            assert tool.get("inputSchema", {}).get("type") == "object"


def test_tools_call_returns_tool_output(make_settings):
    executor = FakeExecutor(
        [
            CommandResult(
                argv=[],
                exit_code=0,
                stdout="ansible [core 2.21.7]\n",
                stderr="",
                timed_out=False,
                duration_ms=1,
                truncated=False,
            )
        ]
    )
    app = create_app(make_settings(token="secret"), executor=executor)
    headers = {
        "Accept": "application/json, text/event-stream",
        "Authorization": "Bearer secret",
    }
    with TestClient(app) as client:
        session_headers = _initialize(client, headers)
        response = _post_rpc(
            client,
            session_headers,
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "ansible_version", "arguments": {}},
            },
        )
        assert response.status_code == 200
        payload = next(m for m in _messages(response) if m.get("id") == 3)
        result = payload["result"]
        assert result.get("isError") in (None, False)
        text = result["content"][0]["text"]
        assert json.loads(text) == {"ok": True, "version": "ansible [core 2.21.7]"}
