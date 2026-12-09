import re
import shutil
import subprocess
from pathlib import Path

import pytest

from oci_mcp.cli import main
from oci_mcp.settings import Settings
from oci_mcp.sudoers import render


def test_lists_exact_commands_per_allowlisted_item() -> None:
    s = Settings(
        package_allowlist=frozenset({"htop", "g++"}),
        service_allowlist=frozenset({"nginx", "app@1.service"}),
    )
    text = render(s, "mcp")
    assert "/usr/bin/apt-get install -y htop" in text
    assert "/usr/bin/apt-get remove -y g++" in text
    assert "/usr/bin/systemctl restart nginx.service" in text
    assert "/usr/bin/systemctl stop app@1.service" in text
    assert "mcp ALL=(root) NOPASSWD: OCI_MCP_CMDS" in text


def test_no_wildcards_for_apt_or_systemctl() -> None:
    text = render(Settings(package_allowlist=frozenset({"htop"})), "mcp")
    for line in text.splitlines():
        if "apt-get" in line or "systemctl" in line:
            assert "*" not in line


def test_iptables_wildcard_only_on_own_chain() -> None:
    text = render(Settings(), "mcp")
    wild = [ln for ln in text.splitlines() if "*" in ln and "iptables" in ln]
    assert wild and all("MCP-INPUT *" in ln for ln in wild)
    assert "iptables -F" not in text and "iptables -P" not in text


def test_empty_allowlists_grant_no_apt_or_systemctl() -> None:
    text = render(Settings(), "mcp")
    assert "apt-get" not in text and "systemctl" not in text


def test_special_characters_are_escaped() -> None:
    text = render(Settings(service_allowlist=frozenset({"a:b"})), "mcp")
    assert "a\\:b.service" in text


def test_cli_prints_sudoers(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cfg = tmp_path / "s.json"
    cfg.write_text('{"package_allowlist": ["htop"]}')
    assert main(["--config", str(cfg), "sudoers", "--user", "svc"]) == 0
    assert "svc ALL=(root) NOPASSWD" in capsys.readouterr().out


VISUDO = shutil.which("visudo")


@pytest.mark.skipif(VISUDO is None, reason="visudo not installed")
def test_visudo_accepts_output(tmp_path: Path) -> None:
    s = Settings(package_allowlist=frozenset({"htop"}), service_allowlist=frozenset({"nginx"}))
    f = tmp_path / "oci-mcp"
    f.write_text(render(s, "mcp"))
    result = subprocess.run(  # noqa: S603
        [str(VISUDO), "-cf", str(f)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(r"parsed OK", result.stdout)
