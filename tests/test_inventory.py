from __future__ import annotations

from ansible_mcp.inventory import is_sensitive_key, redact, summarize_inventory


def test_is_sensitive_key():
    assert is_sensitive_key("ansible_password")
    assert is_sensitive_key("ansible_become_pass")
    assert is_sensitive_key("ansible_ssh_pass")
    assert is_sensitive_key("vault_pass")
    assert is_sensitive_key("api_token")
    assert is_sensitive_key("db_secret")
    assert is_sensitive_key("ansible_ssh_private_key")
    assert not is_sensitive_key("ansible_ssh_private_key_file")
    assert not is_sensitive_key("ansible_user")
    assert not is_sensitive_key("ansible_python_interpreter")
    assert not is_sensitive_key("")


def test_redact_nested_structures():
    data = {
        "ansible_user": "worker",
        "ansible_password": "hunter2",
        "ansible_ssh_private_key_file": "~/.ssh/worker.pem",
        "nested": {
            "api_token": "abc",
            "items": [{"db_secret": "s", "name": "x"}],
        },
    }
    cleaned = redact(data)
    assert cleaned["ansible_user"] == "worker"
    assert cleaned["ansible_password"] == "***"
    assert cleaned["ansible_ssh_private_key_file"] == "~/.ssh/worker.pem"
    assert cleaned["nested"]["api_token"] == "***"
    assert cleaned["nested"]["items"][0] == {"db_secret": "***", "name": "x"}


def test_summarize_inventory():
    raw = {
        "web": {"hosts": ["10.0.0.2", "10.0.0.1"], "vars": {"ansible_password": "x"}},
        "all": {"hosts": ["10.0.0.1", "10.0.0.2"], "children": ["web"]},
        "_meta": {
            "hostvars": {
                "10.0.0.1": {
                    "ansible_user": "worker",
                    "ansible_password": "x",
                    "ansible_ssh_private_key_file": "/keys/worker.pem",
                }
            }
        },
    }

    full = summarize_inventory(raw, include_vars=True)
    assert full["groups"]["web"]["hosts"] == ["10.0.0.1", "10.0.0.2"]
    assert full["groups"]["web"]["vars"]["ansible_password"] == "***"
    assert full["groups"]["all"]["children"] == ["web"]
    assert full["hostvars"]["10.0.0.1"]["ansible_password"] == "***"
    assert full["hostvars"]["10.0.0.1"]["ansible_user"] == "worker"
    assert full["hostvars"]["10.0.0.1"]["ansible_ssh_private_key_file"] == "/keys/worker.pem"

    compact = summarize_inventory(raw, include_vars=False)
    assert "hostvars" not in compact
    assert "vars" not in compact["groups"]["web"]
    assert compact["groups"]["web"]["hosts"] == ["10.0.0.1", "10.0.0.2"]
