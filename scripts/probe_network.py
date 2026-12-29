import json
import subprocess
from pathlib import Path
from router_access import connect, run_python

ROOT = Path(__file__).resolve().parents[1]
auth = json.loads((ROOT / "config/router-auth.local.json").read_text())
config = '\n'.join([
    'proxy = "socks5h://192.0.2.10:17898"',
    'proxy-user = "' + auth["username"] + ':' + auth["password"] + '"',
    'url = "https://api.ipify.org"', 'connect-timeout = 5', 'max-time = 15', 'silent', 'show-error',
])
probe = subprocess.run(["curl.exe", "--config", "-"], input=config.encode(), capture_output=True)
print(json.dumps({"host_socks_probe_exit": probe.returncode, "result": probe.stdout.decode(errors="replace"),
                  "error": probe.stderr.decode(errors="replace")}, ensure_ascii=True))
result = subprocess.run(["wsl", "-d", "claude-az", "-u", "root", "--cd", "/", "--exec", "journalctl",
                         "-u", "sandbox-tunnel", "-n", "20", "--no-pager", "-o", "cat"], capture_output=True)
print(json.dumps({"tunnel_log": result.stdout.decode(errors="replace")}, ensure_ascii=True))
client = connect()
try:
    result = run_python(client, "import subprocess,json; print(json.dumps({'service':subprocess.run(['systemctl','is-active','sandbox-egress'],capture_output=True,text=True).stdout,'log':subprocess.run(['journalctl','-u','sandbox-egress','-n','15','--no-pager','-o','cat'],capture_output=True,text=True).stdout}))")
    print(json.dumps(result, ensure_ascii=True))
finally:
    client.close()
