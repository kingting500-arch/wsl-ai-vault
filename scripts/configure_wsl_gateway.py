"""Switch the local gateway's exchange directory to the installed WSL filesystem."""
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def wsl_json(args):
    result = subprocess.run(["wsl", "-d", "claude-az", "-u", "root", "--cd", "/", "--exec", *args],
                             capture_output=True, check=True)
    return json.loads(result.stdout)

route = wsl_json(["ip", "-j", "-4", "route", "show", "table", "main", "default", "dev", "eth0"])[0]
addresses = wsl_json(["ip", "-j", "-4", "address", "show", "dev", "eth0"])[0]["addr_info"]
host = route["gateway"]
guest = next(x["local"] for x in addresses if x["family"] == "inet")
settings = json.loads((ROOT / "config/host.local.json").read_text(encoding="utf-8"))
settings.update(bind_host=host, allowed_clients=[host + "/32", guest + "/32"], exchange_mode="wsl",
                io_root=r"\\wsl.localhost\claude-az\home\dev\workspace\io")
(ROOT / "config/host.wsl.local.json").write_text(json.dumps(settings, ensure_ascii=True, indent=2), encoding="utf-8")
bridge = json.loads((ROOT / "config/bridge.local.json").read_text())
bridge["gateway"] = f"http://{host}:18100"
(ROOT / "config/bridge.wsl.local.json").write_text(json.dumps(bridge, indent=2), encoding="utf-8")
(ROOT / "runtime/setup/wsl-addresses.json").write_text(json.dumps({"host_gateway": host, "wsl_address": guest}, indent=2), encoding="utf-8")
print(json.dumps({"host_gateway": host, "wsl_address": guest, "exchange_mode": "wsl"}))
