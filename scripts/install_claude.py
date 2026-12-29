"""Pin and verify the official Linux binary without logging in or creating an account."""
import hashlib
import json
import re
import subprocess
from pathlib import Path
import httpx

ROOT = Path(__file__).resolve().parents[1]
base = "https://downloads.claude.ai/claude-code-releases"
with httpx.Client(timeout=180, follow_redirects=True) as client:
    version_response = client.get(base + "/latest")
    version_response.raise_for_status()
    version = version_response.text.strip()
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise RuntimeError("Invalid upstream version")
    manifest_response = client.get(f"{base}/{version}/manifest.json")
    manifest_response.raise_for_status()
    manifest = manifest_response.json()["platforms"]["linux-x64"]
    package = client.get(f"{base}/{version}/linux-x64/claude")
    package.raise_for_status()
    digest = hashlib.sha256(package.content).hexdigest()
    if digest != manifest["checksum"]:
        raise RuntimeError("Claude binary SHA-256 mismatch")
    result = subprocess.run(["wsl", "-d", "claude-az", "-u", "root", "--cd", "/", "--exec",
                             "bash", "-c", "install -d -m 755 /opt/claude/bin; cat > /opt/claude/bin/claude; chmod 755 /opt/claude/bin/claude"], input=package.content)
    result.check_returncode()
    (ROOT / "validation/claude-download.json").write_text(json.dumps({
        "version": version, "source": f"{base}/{version}/linux-x64/claude",
        "sha256": digest, "manifest_match": True, "login_performed": False}, indent=2), encoding="utf-8")
print("Verified Claude Code binary installed; no login performed.")
