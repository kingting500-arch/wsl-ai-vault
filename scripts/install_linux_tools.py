"""Download official signed-repository/browser tools and verify sing-box release digest."""
import hashlib
import io
import json
import subprocess
import tarfile
from pathlib import Path
import httpx

ROOT = Path(__file__).resolve().parents[1]
downloads = ROOT / "runtime/downloads"
downloads.mkdir(exist_ok=True)
with httpx.Client(timeout=120, follow_redirects=True) as client:
    release = client.get("https://api.github.com/repos/SagerNet/sing-box/releases/latest").json()
    asset = next(a for a in release["assets"] if a["name"] == "sing-box-" + release["tag_name"].lstrip("v") + "-linux-amd64.tar.gz")
    package = client.get(asset["browser_download_url"])
    package.raise_for_status()
    digest = hashlib.sha256(package.content).hexdigest()
    if asset.get("digest") != "sha256:" + digest:
        raise RuntimeError("Missing or mismatched upstream sing-box SHA-256 digest")
    (downloads / asset["name"]).write_bytes(package.content)
    with tarfile.open(fileobj=io.BytesIO(package.content), mode="r:gz") as archive:
        binary = next(x for x in archive.getmembers() if x.name.endswith("/sing-box") and x.isfile())
        contents = archive.extractfile(binary).read()
    completed = subprocess.run(["wsl", "-d", "claude-az", "-u", "root", "--cd", "/", "--exec",
                                "bash", "-c", "cat > /usr/local/bin/sing-box && chmod 755 /usr/local/bin/sing-box"], input=contents)
    completed.check_returncode()
    (ROOT / "validation/sing-box-download.json").write_text(json.dumps({
        "version": release["tag_name"], "source": asset["browser_download_url"],
        "sha256": digest, "matches_release_digest": True}, indent=2), encoding="utf-8")
print("sing-box installed and release SHA-256 verified", flush=True)
script = r'''
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
curl -fL --retry 2 https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb -o /var/tmp/sandbox-chrome.deb
apt-get install -y --no-install-recommends /var/tmp/sandbox-chrome.deb
python3 -m venv /opt/sandbox-mcp
/opt/sandbox-mcp/bin/pip install 'mcp==2.3.0' 'httpx==0.28.1'
'''
with (ROOT / "runtime/setup/linux-tools.log").open("wb") as log:
    result = subprocess.run(["wsl", "-d", "claude-az", "-u", "root", "--cd", "/", "--exec", "bash", "-s"],
                             input=script.encode(), stdout=log, stderr=subprocess.STDOUT)
result.check_returncode()
print("Chrome and Linux MCP dependencies installed", flush=True)
