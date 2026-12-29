"""Exercise real egress and both failure modes; restore services in finally blocks."""
import json
import atexit
import ctypes
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from router_access import connect, run_python

ROOT = Path(__file__).resolve().parents[1]
# Share the launcher's lock: a user must never be invited into a fault test.
kernel = ctypes.WinDLL("kernel32", use_last_error=True)
kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
kernel.CreateMutexW.restype = ctypes.c_void_p
kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
kernel.ReleaseMutex.argtypes = [ctypes.c_void_p]
kernel.CloseHandle.argtypes = [ctypes.c_void_p]
mutex = kernel.CreateMutexW(None, False, "Local\\ArizonaSandboxStartup")
if not mutex or kernel.WaitForSingleObject(mutex, 0) not in {0, 0x80}:
    raise RuntimeError("Arizona Sandbox startup or verification is already running")
atexit.register(lambda: (kernel.ReleaseMutex(mutex), kernel.CloseHandle(mutex)))
expected = json.loads((ROOT / "config/network.json").read_text())["expected_egress"]
prefix = ["wsl", "-d", "claude-az", "-u", "root", "--cd", "/", "--exec"]


def command(args, timeout=45):
    result = subprocess.run(prefix + args, capture_output=True, timeout=timeout)
    return {"exit": result.returncode, "stdout": result.stdout.decode(errors="replace").strip(),
            "stderr": result.stderr.decode(errors="replace").strip()}


def curl(url, direct=False, timeout=25):
    args = ["curl", "--noproxy", "*", "-fsS", "--connect-timeout", str(min(10, timeout)), "--max-time", str(timeout)]
    if direct:
        args += ["--interface", "eth0"]
    return command(args + [url])


def failure_probe():
    capture = subprocess.Popen(prefix + ["timeout", "12", "tcpdump", "-l", "-nn", "-Q", "out", "-i", "eth0",
        "(ip or ip6) and not (tcp and dst host 192.0.2.10 and dst port 17898) and not (tcp and dst host 172.16.0.1 and dst port 18100)"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    time.sleep(.3)
    cases = {"direct_ipv4": curl("https://1.1.1.1", direct=True, timeout=2),
             "direct_ipv6": curl("https://[2606:4700:4700::1111]", direct=True, timeout=2),
             "other_lan_port": curl("http://192.0.2.10:22", direct=True, timeout=2),
             "normal_domain": curl("https://api.ipify.org", timeout=3)}
    output, info = capture.communicate(timeout=16)
    cases["capture_exit"] = capture.returncode
    cases["capture_valid"] = capture.returncode == 124 and b"listening on eth0" in info
    cases["unexpected_egress_packets"] = len([line for line in output.decode().splitlines() if line.strip()])
    cases["passed"] = all(cases[name]["exit"] != 0 for name in [
        "direct_ipv4", "direct_ipv6", "other_lan_port", "normal_domain"]) and not output.strip() and cases["capture_valid"]
    return cases


report = {"tested_at": datetime.now(timezone.utc).isoformat(), "expected_egress": expected, "baseline": {}}
for name, url in {"ipify": "https://api.ipify.org", "icanhazip": "https://ipv4.icanhazip.com/",
                  "cloudflare": "https://www.cloudflare.com/cdn-cgi/trace"}.items():
    result = curl(url)
    report["baseline"][name] = result
    if result["exit"] or expected not in result["stdout"]:
        (ROOT / "validation/network-fault-tests.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        raise RuntimeError("Baseline egress is not ready: " + name)
print("Three independent endpoints verified the selected egress", flush=True)
try:
    command(["systemctl", "stop", "sandbox-tunnel"])
    report["tunnel_stopped"] = failure_probe()
finally:
    command(["systemctl", "start", "sandbox-tunnel"])
client = connect()
try:
    run_python(client, "import subprocess,json; subprocess.run(['systemctl','stop','sandbox-egress'],check=True); print(json.dumps({'stopped':True}))")
    report["router_egress_stopped"] = failure_probe()
finally:
    run_python(client, "import subprocess,json; subprocess.run(['systemctl','start','sandbox-egress'],check=True); print(json.dumps({'started':True}))", timeout=45)
    client.close()
command(["systemctl", "restart", "sandbox-tunnel"])
time.sleep(1)
report["restored"] = curl("https://api.ipify.org")
report["all_passed"] = (report["tunnel_stopped"]["passed"] and report["router_egress_stopped"]["passed"]
                          and report["restored"]["stdout"] == expected)
(ROOT / "validation/network-fault-tests.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
print(json.dumps(report, indent=2))
raise SystemExit(int(not report["all_passed"]))
