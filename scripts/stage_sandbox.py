"""Copy source and credentials through stdin, never mount a Windows drive."""
import io
import json
import subprocess
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
mapping = {
    "config/network.json": ("etc/arizona-sandbox/network.json", 0o644),
    "sandbox/render_network.py": ("usr/local/sbin/sandbox-render-network", 0o755),
    "sandbox/sandbox-firewall": ("usr/local/sbin/sandbox-firewall", 0o755),
    "sandbox/sandbox-firewall.service": ("etc/systemd/system/sandbox-firewall.service", 0o644),
    "sandbox/sandbox-tunnel.service": ("etc/systemd/system/sandbox-tunnel.service", 0o644),
    "sandbox/preflight.py": ("usr/local/bin/sandbox-preflight", 0o755),
    "sandbox/gpu-status.py": ("usr/local/bin/nvidia-smi", 0o755),
    "sandbox/sandbox-browser": ("usr/local/bin/sandbox-browser", 0o755),
    "sandbox/arizona-sandbox-browser.desktop": ("opt/arizona-sandbox/arizona-sandbox-browser.desktop", 0o644),
    "sandbox/install-browser-entry.sh": ("opt/arizona-sandbox/install-browser-entry.sh", 0o755),
    "arizona_sandbox/mcp_bridge.py": ("opt/sandbox-mcp/bridge.py", 0o644),
    "config/router-auth.local.json": ("etc/arizona-sandbox/router-auth.json", 0o600),
    "config/bridge.token": ("home/dev/.config/arizona-sandbox/bridge.token", 0o600),
}
data = io.BytesIO()
with tarfile.open(fileobj=data, mode="w") as archive:
    for local, (remote, mode) in mapping.items():
        content = (ROOT / local).read_bytes().replace(b"\r\n", b"\n")
        info = tarfile.TarInfo(remote)
        info.size, info.mode = len(content), mode
        archive.addfile(info, io.BytesIO(content))
data.seek(0)
result = subprocess.run(["wsl", "-d", "claude-az", "-u", "root", "--cd", "/", "--exec", "tar", "-xf", "-", "-C", "/"], input=data.read())
result.check_returncode()
script = r'''
set -euo pipefail
install -d -o dev -g dev -m 700 /home/dev/.config /home/dev/.cache
chown -R dev:dev /home/dev/.config/arizona-sandbox
chmod 700 /home/dev/.config/arizona-sandbox
install -d -m 755 /etc/opt/chrome/policies/managed
printf '%s\n' '{"WebRtcIPHandling":"disable_non_proxied_udp","DnsOverHttpsMode":"off","MetricsReportingEnabled":false,"BrowserSignin":0,"SyncDisabled":true}' >/etc/opt/chrome/policies/managed/sandbox.json
cat >/usr/local/bin/claude <<'EOF'
#!/usr/bin/env bash
exec /usr/local/bin/sandbox-preflight --claude "$@"
EOF
chmod 755 /usr/local/bin/claude
cat >/usr/local/bin/local-gpu-bridge <<'EOF'
#!/usr/bin/env bash
export SANDBOX_BRIDGE_CONFIG=/etc/arizona-sandbox/bridge.json
exec /opt/sandbox-mcp/bin/python /opt/sandbox-mcp/bridge.py
EOF
chmod 755 /usr/local/bin/local-gpu-bridge
install -d -o dev -g dev -m 700 /home/dev/.claude
cat >/home/dev/.claude/settings.json <<'EOF'
{"env":{"CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC":"1","DISABLE_AUTOUPDATER":"1"}}
EOF
cat >/home/dev/.claude.json <<'EOF'
{"mcpServers":{"local-gpu-bridge":{"type":"stdio","command":"/usr/local/bin/local-gpu-bridge","args":[]}}}
EOF
chown dev:dev /home/dev/.claude.json /home/dev/.claude/settings.json
chmod 600 /home/dev/.claude.json /home/dev/.claude/settings.json
install -d /usr/local/share/applications
cat >/usr/local/share/applications/google-chrome.desktop <<'EOF'
[Desktop Entry]
Version=1.0
Type=Application
Name=Arizona Sandbox Browser
Exec=/usr/local/bin/sandbox-preflight --chrome %U
Icon=google-chrome
Terminal=false
Categories=Network;WebBrowser;
EOF
/usr/local/sbin/sandbox-render-network
/opt/arizona-sandbox/install-browser-entry.sh
/usr/local/bin/sing-box check -c /etc/arizona-sandbox/sing-box.json
nft -c -f /etc/arizona-sandbox/firewall.nft
systemctl daemon-reload
printf 'SANDBOX_STAGED_CONFIG_CHECK_PASSED\n'
'''
result = subprocess.run(["wsl", "-d", "claude-az", "-u", "root", "--cd", "/", "--exec", "bash", "-s"], input=script.encode(), capture_output=True)
(ROOT / "runtime/setup/sandbox-staging.log").write_bytes(result.stdout + result.stderr)
print(json.dumps({"exit_code": result.returncode, "output": result.stdout.decode(errors="replace"),
                  "error": result.stderr.decode(errors="replace")}, ensure_ascii=True))
result.check_returncode()
