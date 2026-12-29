"""Update only the gate, preserving user settings and login state."""
import io
import subprocess
import tarfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
buffer = io.BytesIO()
with tarfile.open(fileobj=buffer, mode="w") as archive:
    for source, target in [("sandbox/preflight.py", "usr/local/bin/sandbox-preflight"),
                           ("sandbox/render_network.py", "usr/local/sbin/sandbox-render-network"),
                           ("sandbox/gpu-status.py", "usr/local/bin/nvidia-smi"),
                           ("sandbox/sandbox-firewall", "usr/local/sbin/sandbox-firewall"),
                           ("sandbox/sandbox-firewall.service", "etc/systemd/system/sandbox-firewall.service")]:
        content = (root / source).read_bytes().replace(b"\r\n", b"\n")
        info = tarfile.TarInfo(target)
        info.size, info.mode = len(content), (0o644 if target.endswith(".service") else 0o755)
        archive.addfile(info, io.BytesIO(content))
subprocess.run(["wsl", "-d", "claude-az", "-u", "root", "--exec", "tar", "-xf", "-", "-C", "/"],
               input=buffer.getvalue(), check=True)
print("Preflight updated; user state preserved.")
