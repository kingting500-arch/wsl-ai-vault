"""Activate the reviewed distro-local network policy and reboot only that distro."""
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def run(script: bytes):
    result = subprocess.run(["wsl", "-d", "claude-az", "-u", "root", "--cd", "/", "--exec", "bash", "-s"],
                             input=script, capture_output=True)
    with (ROOT / "runtime/setup/sandbox-activation.log").open("ab") as log:
        log.write(result.stdout + result.stderr)
    if result.returncode:
        print(json.dumps({"exit_code": result.returncode, "error": result.stderr.decode(errors="replace")}, ensure_ascii=True))
        result.check_returncode()

content = (ROOT / "sandbox/wsl.conf").read_text()
firewall = (ROOT / "sandbox/sandbox-firewall").read_text()
tz = json.loads((ROOT / "config/network.json").read_text(encoding="utf-8")).get("timezone", "America/Los_Angeles")
run(("set -euo pipefail\ncat >/etc/wsl.conf <<'SANDBOX_WSL_CONF'\n" + content +
     "\nSANDBOX_WSL_CONF\ncat >/usr/local/sbin/sandbox-firewall <<'SANDBOX_FIREWALL'\n" + firewall +
     "\nSANDBOX_FIREWALL\n" + f'''
chmod 755 /usr/local/sbin/sandbox-firewall
ln -snf /usr/share/zoneinfo/{tz} /etc/localtime
printf '{tz}\\n' >/etc/timezone
systemctl disable --now systemd-resolved.service
rm -f /etc/resolv.conf
printf 'nameserver 1.1.1.1\\noptions timeout:5 attempts:2\\n' >/etc/resolv.conf
systemctl enable sandbox-firewall.service sandbox-tunnel.service
systemctl start sandbox-firewall.service sandbox-tunnel.service
''').encode())
subprocess.run(["wsl", "--terminate", "claude-az"], capture_output=True, check=True)
run(b"set -e\nsystemctl is-active sandbox-firewall sandbox-tunnel\ncat /etc/timezone\n")
print("Distro-local firewall and TUN enabled; only claude-az was restarted.")
