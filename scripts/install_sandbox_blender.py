"""Install the official Linux build in WSL after verifying its published SHA-256."""
import hashlib
import json
import subprocess
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
version = "4.5.14"
name = f"blender-{version}-linux-x64.tar.xz"
base = "https://download.blender.org/release/Blender4.5/"
archive = ROOT / "runtime/downloads" / name
with httpx.Client(timeout=120, follow_redirects=True) as client:
    manifest = client.get(base + f"blender-{version}.sha256")
    manifest.raise_for_status()
    digest = next(line.split()[0] for line in manifest.text.splitlines() if line.split()[-1].lstrip("*") == name)
    if not archive.exists() or hashlib.file_digest(archive.open("rb"), "sha256").hexdigest() != digest:
        with client.stream("GET", base + name) as response, archive.open("wb") as output:
            response.raise_for_status()
            for chunk in response.iter_bytes(1024 * 1024):
                output.write(chunk)
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise RuntimeError("Official Blender checksum mismatch")
print("Official Linux Blender archive verified", flush=True)
command = ["wsl", "-d", "claude-az", "-u", "root", "--cd", "/", "--exec"]
with archive.open("rb") as stream:
    subprocess.run(command + ["tar", "-xJf", "-", "--no-same-owner", "-C", "/opt"], stdin=stream, check=True)
subprocess.run(command + ["ln", "-sfn", f"/opt/blender-{version}-linux-x64/blender", "/usr/local/bin/blender"], check=True)
report = {"version": version, "source": base + name, "sha256": digest, "checksum_verified": True,
          "installation": f"/opt/blender-{version}-linux-x64", "renderer_verified": False}
(ROOT / "validation/sandbox-blender-install.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
print(json.dumps(report), flush=True)
