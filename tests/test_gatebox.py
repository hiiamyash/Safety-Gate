"""Gate box: firewall template and the rootless namespace end-to-end test."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NFT = os.environ.get("NFT") or shutil.which("nft")


def test_template_has_every_placeholder_filled_by_up_sh():
    tmpl = (ROOT / "gatebox/gatebox.nft.in").read_text()
    up = (ROOT / "gatebox/up.sh").read_text()
    import re
    for name in set(re.findall(r"@([A-Z_]+)@", tmpl)):
        assert f"s|@{name}@|" in up, name


def test_up_loads_firewall_before_attaching_ports():
    up = (ROOT / "gatebox/up.sh").read_text()
    assert up.index('"$NFT" -f') < up.index('master "$BR"')


def userns_ok() -> bool:
    try:
        return subprocess.run(["unshare", "-Urn", "true"], capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@pytest.mark.skipif(not NFT or not userns_ok(), reason="needs nft and unprivileged user namespaces")
def test_gatebox_in_namespaces():
    r = subprocess.run(["timeout", "-k", "5", "150", str(ROOT / "gatebox/test-netns.sh")],
                       cwd=ROOT, env={**os.environ, "NFT": NFT}, capture_output=True, text=True)
    assert "ALL GATEBOX NETNS TESTS PASSED" in r.stdout, r.stdout[-3000:] + r.stderr[-2000:]
