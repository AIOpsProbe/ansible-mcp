from __future__ import annotations

import pytest

from ansible_mcp.config import Settings
from ansible_mcp.guards import (
    GuardError,
    ensure_module_allowed,
    extract_token,
    require_writable,
    resolve_inventory,
    resolve_playbook,
    token_matches,
    validate_playbook_name,
)


def test_extract_token_from_bearer_or_api_key():
    assert extract_token({"authorization": "Bearer abc"}) == "abc"
    assert extract_token({"authorization": "bearer  abc "}) == "abc"
    assert extract_token({"x-api-key": "xyz"}) == "xyz"
    assert extract_token({"authorization": "Basic abc"}) is None
    assert extract_token({}) is None


def test_token_matches():
    settings = Settings(token="s3cret")
    assert token_matches(settings, {"authorization": "Bearer s3cret"})
    assert token_matches(settings, {"x-api-key": "s3cret"})
    assert not token_matches(settings, {"authorization": "Bearer wrong"})
    assert not token_matches(settings, {})
    # No token configured disables authentication.
    assert token_matches(Settings(token=None), {})


def test_read_only_blocks_mutations():
    read_only = Settings(read_only=True)
    with pytest.raises(GuardError):
        require_writable(read_only, "run_ad_hoc")
    require_writable(Settings(read_only=False), "run_ad_hoc")


def test_module_allowlist():
    unrestricted = Settings()
    assert ensure_module_allowed(unrestricted, "shell") == "shell"

    restricted = Settings(allowed_modules=frozenset({"ping", "command"}))
    assert ensure_module_allowed(restricted, " command ") == "command"
    with pytest.raises(GuardError, match="not allowed"):
        ensure_module_allowed(restricted, "shell")
    with pytest.raises(GuardError, match="must not be empty"):
        ensure_module_allowed(restricted, "  ")


@pytest.mark.parametrize("name", ["site.yml", "restart-nginx.yaml", "a.b_c-1.yml"])
def test_validate_playbook_name_accepts_plain_names(name):
    assert validate_playbook_name(name) == name


@pytest.mark.parametrize(
    "name",
    [
        "",
        "   ",
        "../site.yml",
        "/etc/passwd",
        "sub/site.yml",
        "..\\site.yml",
        "site.txt",
        "site.yml.bak",
        ".hidden.yml",
        "bad name.yml",
    ],
)
def test_validate_playbook_name_rejects_bad_names(name):
    with pytest.raises(GuardError):
        validate_playbook_name(name)


def test_resolve_playbook_stays_in_directory(tmp_path):
    playbook_dir = tmp_path / "playbooks"
    playbook_dir.mkdir()
    target = playbook_dir / "site.yml"
    target.write_text("- hosts: all\n", encoding="utf-8")

    settings = Settings(playbook_dir=playbook_dir)
    assert resolve_playbook(settings, "site.yml", must_exist=True) == target.resolve()

    with pytest.raises(GuardError, match="not found"):
        resolve_playbook(settings, "missing.yml", must_exist=True)

    outside = tmp_path / "outside.yml"
    outside.write_text("- hosts: all\n", encoding="utf-8")
    link = playbook_dir / "escape.yml"
    link.symlink_to(outside)
    with pytest.raises(GuardError, match="escapes"):
        resolve_playbook(settings, "escape.yml", must_exist=False)


def test_resolve_inventory(settings, tmp_path):
    assert resolve_inventory(settings, None) == settings.inventory.resolve()
    assert resolve_inventory(settings, str(settings.inventory)) == settings.inventory.resolve()

    with pytest.raises(GuardError, match="does not exist"):
        resolve_inventory(settings, str(tmp_path / "missing.ini"))

    relative = tmp_path / "custom.ini"
    relative.write_text("[all]\n", encoding="utf-8")
    monkeypatch_cwd = relative.parent
    import os

    old = os.getcwd()
    try:
        os.chdir(monkeypatch_cwd)
        assert resolve_inventory(settings, "custom.ini") == relative.resolve()
    finally:
        os.chdir(old)
