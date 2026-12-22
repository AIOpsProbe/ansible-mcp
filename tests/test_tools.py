from __future__ import annotations

import json

from ansible_mcp.executor import CommandResult, ExecutorError
from ansible_mcp.tools import Toolset

from conftest import FakeExecutor


def ok_result(stdout: str = "", stderr: str = "") -> CommandResult:
    return CommandResult(
        argv=[],
        exit_code=0,
        stdout=stdout,
        stderr=stderr,
        timed_out=False,
        duration_ms=5,
        truncated=False,
    )


async def test_ansible_version_returns_first_line(settings):
    executor = FakeExecutor([ok_result("ansible [core 2.21.7]\n  config file = None\n")])
    toolset = Toolset(settings, executor)
    payload = json.loads(await toolset.ansible_version())
    assert payload == {"ok": True, "version": "ansible [core 2.21.7]"}


async def test_save_and_check_playbook(settings):
    executor = FakeExecutor([ok_result("playbook: site.yml")])
    toolset = Toolset(settings, executor)

    saved = json.loads(
        await toolset.save_playbook("site.yml", "- hosts: all\n  tasks: []\n")
    )
    assert saved["ok"] is True
    assert saved["path"].endswith("playbooks/site.yml")
    assert (settings.playbook_dir / "site.yml").is_file()

    again = json.loads(
        await toolset.save_playbook("site.yml", "- hosts: all\n")
    )
    assert again["ok"] is False
    assert "already exists" in again["error"]

    replaced = json.loads(
        await toolset.save_playbook("site.yml", "- hosts: web\n", overwrite=True)
    )
    assert replaced["ok"] is True
    assert (settings.playbook_dir / "site.yml").read_text(encoding="utf-8") == "- hosts: web\n"

    checked = json.loads(await toolset.check_playbook("site.yml"))
    assert checked["ok"] is True
    argv, _timeout = executor.calls[0]
    assert argv[:2] == ["ansible-playbook", "--syntax-check"]
    assert "-i" in argv
    assert str(settings.inventory.resolve()) in argv
    assert argv[-1] == str((settings.playbook_dir / "site.yml").resolve())


async def test_save_playbook_rejects_path_traversal(settings, tmp_path):
    executor = FakeExecutor()
    toolset = Toolset(settings, executor)
    payload = json.loads(await toolset.save_playbook("../evil.yml", "- hosts: all\n"))
    assert payload["ok"] is False
    assert not (tmp_path / "evil.yml").exists()
    assert executor.calls == []


async def test_read_only_blocks_mutating_tools(make_settings):
    settings = make_settings(read_only=True)
    executor = FakeExecutor()
    toolset = Toolset(settings, executor)

    (settings.playbook_dir).mkdir(parents=True, exist_ok=True)
    (settings.playbook_dir / "site.yml").write_text("- hosts: all\n", encoding="utf-8")

    for payload in [
        json.loads(await toolset.run_ad_hoc("all", "ping")),
        json.loads(await toolset.save_playbook("new.yml", "- hosts: all\n")),
        json.loads(await toolset.run_playbook("site.yml")),
    ]:
        assert payload["ok"] is False
        assert "read-only" in payload["error"]
    assert executor.calls == []

    # Read-only tools still work.
    executor._results.append(ok_result("pong"))
    ping = json.loads(await toolset.ping_hosts())
    assert ping["ok"] is True


async def test_module_allowlist_enforced(make_settings):
    settings = make_settings(allowed_modules=frozenset({"ping", "command"}))
    executor = FakeExecutor()
    toolset = Toolset(settings, executor)

    blocked = json.loads(await toolset.run_ad_hoc("all", "shell", args="id"))
    assert blocked["ok"] is False
    assert "not allowed" in blocked["error"]
    assert executor.calls == []

    allowed = json.loads(await toolset.run_ad_hoc("web", "command", args="uptime"))
    assert allowed["ok"] is True
    argv, _timeout = executor.calls[0]
    assert argv == [
        "ansible",
        "web",
        "-i",
        str(settings.inventory.resolve()),
        "-m",
        "command",
        "-a",
        "uptime",
    ]


async def test_timeout_is_clamped_to_max(settings):
    executor = FakeExecutor()
    toolset = Toolset(settings, executor)
    await toolset.run_ad_hoc("all", "ping", timeout=99999)
    _argv, timeout = executor.calls[0]
    assert timeout == settings.max_timeout


async def test_ping_hosts_uses_ping_timeout(settings):
    executor = FakeExecutor()
    toolset = Toolset(settings, executor)
    await toolset.ping_hosts("web")
    argv, timeout = executor.calls[0]
    assert argv == [
        "ansible",
        "web",
        "-i",
        str(settings.inventory.resolve()),
        "-m",
        "ping",
    ]
    assert timeout == settings.ping_timeout


async def test_run_playbook_passes_extra_vars(settings):
    settings.playbook_dir.mkdir(parents=True, exist_ok=True)
    (settings.playbook_dir / "restart.yml").write_text("- hosts: web\n", encoding="utf-8")
    executor = FakeExecutor()
    toolset = Toolset(settings, executor)

    payload = json.loads(
        await toolset.run_playbook(
            "restart.yml", extra_vars={"service": "nginx", "retries": 2}
        )
    )
    assert payload["ok"] is True
    argv, timeout = executor.calls[0]
    assert argv[:4] == [
        "ansible-playbook",
        "-i",
        str(settings.inventory.resolve()),
        str((settings.playbook_dir / "restart.yml").resolve()),
    ]
    assert argv[4] == "--extra-vars"
    assert json.loads(argv[5]) == {"service": "nginx", "retries": 2}
    assert timeout == settings.playbook_timeout


async def test_list_inventory_redacts_secrets(settings):
    raw = {
        "web": {"hosts": ["10.0.0.1"], "vars": {"ansible_password": "pw"}},
        "_meta": {
            "hostvars": {
                "10.0.0.1": {
                    "ansible_user": "worker",
                    "ansible_password": "pw",
                    "ansible_ssh_private_key_file": "/keys/worker.pem",
                }
            }
        },
    }
    executor = FakeExecutor([ok_result(json.dumps(raw))])
    toolset = Toolset(settings, executor)

    payload = json.loads(await toolset.list_inventory())
    assert payload["ok"] is True
    assert payload["groups"]["web"]["hosts"] == ["10.0.0.1"]
    assert payload["groups"]["web"]["vars"]["ansible_password"] == "***"
    hostvars = payload["hostvars"]["10.0.0.1"]
    assert hostvars["ansible_password"] == "***"
    assert hostvars["ansible_user"] == "worker"
    assert hostvars["ansible_ssh_private_key_file"] == "/keys/worker.pem"

    executor._results.append(ok_result(json.dumps(raw)))
    compact = json.loads(await toolset.list_inventory(include_vars=False))
    assert "hostvars" not in compact
    assert "vars" not in compact["groups"]["web"]


async def test_list_inventory_handles_invalid_json(settings):
    executor = FakeExecutor([ok_result("not json")])
    toolset = Toolset(settings, executor)
    payload = json.loads(await toolset.list_inventory())
    assert payload["ok"] is False
    assert "failed to parse" in payload["error"]


async def test_executor_error_is_reported(settings):
    executor = FakeExecutor([ExecutorError("executable not found: 'ansible'")])
    toolset = Toolset(settings, executor)
    payload = json.loads(await toolset.run_ad_hoc("all", "ping"))
    assert payload["ok"] is False
    assert "executable not found" in payload["error"]


async def test_timed_out_result_marks_ok_false(settings):
    timeout_result = CommandResult(
        argv=[],
        exit_code=-15,
        stdout="",
        stderr="",
        timed_out=True,
        duration_ms=30000,
        truncated=False,
    )
    executor = FakeExecutor([timeout_result])
    toolset = Toolset(settings, executor)
    payload = json.loads(await toolset.ping_hosts())
    assert payload["ok"] is False
    assert payload["timed_out"] is True
    assert "timed out" in payload["error"]
