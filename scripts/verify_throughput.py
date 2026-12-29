import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

root = Path(__file__).resolve().parents[1]
prefix = ["wsl", "-d", "claude-az", "-u", "dev", "--exec", "curl", "--noproxy", "*", "-4fsS"]
result = subprocess.run(prefix + ["--max-time", "50", "-o", "/dev/null", "-w", "%{json}",
    "https://speed.cloudflare.com/__down?bytes=50000000"], capture_output=True, timeout=55)
report = {"tested_at": datetime.now(timezone.utc).isoformat(), "download_exit": result.returncode,
          "error": result.stderr.decode(errors="replace")}
values = json.loads(result.stdout)
report["download"] = {key: values.get(key) for key in ["http_code", "size_download", "time_total", "time_starttransfer", "speed_download"]}
report["mbps_including_setup"] = round(values.get("speed_download", 0) * 8 / 1e6, 2)
report["sequential_egress_checks"] = []
for index in range(6):
    url = ["https://api.ipify.org", "https://ipv4.icanhazip.com/", "https://1.1.1.1/cdn-cgi/trace"][index % 3]
    start = time.monotonic()
    checked = subprocess.run(prefix + ["--connect-timeout", "10", "--max-time", "20", url], capture_output=True, timeout=25)
    report["sequential_egress_checks"].append({"endpoint":url, "exit":checked.returncode,
         "expected_egress": checked.returncode == 0 and b"203.0.113.10" in checked.stdout,
         "elapsed_seconds":round(time.monotonic()-start,2)})
report["all_egress_checks_passed"] = all(x["expected_egress"] for x in report["sequential_egress_checks"])
(root / "validation/throughput.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
print(json.dumps(report, indent=2))
