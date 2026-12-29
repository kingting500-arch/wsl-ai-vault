#!/usr/bin/python3
"""Every failure blocks launching the application. No cached egress success."""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path


def inspect():
    network = json.loads(Path("/etc/arizona-sandbox/network.json").read_text())
    expected_tz = network.get("timezone", "America/Los_Angeles")
    expected_locale = network.get("locale", "en_US.UTF-8")
    checks = {}
    checks["provisioning_complete"] = not Path("/etc/arizona-sandbox/NOT_READY").exists()
    checks["no_proxy_environment"] = not any("proxy" in key.lower() for key in os.environ)
    checks["timezone"] = (Path("/etc/timezone").read_text().strip() == expected_tz
                           and str(Path("/etc/localtime").resolve()).endswith("/" + expected_tz))
    default_locale = Path("/etc/default/locale").read_text() if Path("/etc/default/locale").exists() else ""
    checks["locale_aligned"] = f"LANG={expected_locale}" in default_locale
    mounts = Path("/proc/mounts").read_text()
    checks["no_windows_drives"] = not any(
        re.search(r"^\w:|\s/mnt/[a-z](?:\s|/)|\sdrvfs\s|aname=drvfs", line, re.I)
        for line in mounts.splitlines())
    checks["no_windows_interop"] = not Path("/proc/sys/fs/binfmt_misc/WSLInterop").exists()
    checks["ipv6_disabled"] = Path("/proc/sys/net/ipv6/conf/all/disable_ipv6").read_text().strip() == "1"
    checks["tunnel_running"] = subprocess.run(["systemctl", "is-active", "--quiet", "sandbox-tunnel"],
                                               capture_output=True).returncode == 0
    boot = Path("/run/sandbox/firewall.ready")
    checks["firewall_this_boot"] = (boot.exists() and boot.stat().st_uid == 0 and
                                      boot.read_text() == Path("/proc/sys/kernel/random/boot_id").read_text())
    checks["expected_egress"] = False
    details = {
        "status": "unavailable",
        "expected_ip": network["expected_egress"],
        "timezone": expected_tz,
        "location": f"{network.get('city', 'Los Angeles')}, {network.get('region', 'CA')}",
        "attempts": [],
    }
    if not checks["no_proxy_environment"]:
        details["status"] = "skipped_invalid_environment"
        return checks, details
    # A failed checker can use a second checker through the SAME mandatory tunnel.
    # A returned wrong IP blocks immediately; it is never hidden by another result.
    for endpoint in ["https://api.ipify.org", "https://ipv4.icanhazip.com"]:
        t0 = time.monotonic()
        result = subprocess.run(["curl", "--noproxy", "*", "-4fsS", "--connect-timeout", "8",
                                 "--max-time", "15", endpoint], capture_output=True, text=True)
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        details["attempts"].append({"endpoint": endpoint, "curl_exit": result.returncode, "latency_ms": elapsed_ms})
        if result.returncode == 0:
            observed = result.stdout.strip()
            checks["expected_egress"] = observed == network["expected_egress"]
            details["observed_ip"] = observed
            details["latency_ms"] = elapsed_ms
            details["status"] = "matched" if checks["expected_egress"] else "mismatch"
            return checks, details
    return checks, details


def apply_us_runtime_env(expected_tz: str = "America/Los_Angeles", expected_locale: str = "en_US.UTF-8"):
    os.environ["TZ"] = expected_tz
    os.environ["LANG"] = expected_locale
    os.environ["LC_ALL"] = expected_locale
    os.environ["LANGUAGE"] = "en_US:en"


def ensure_gui_ime_and_gpu():
    os.environ["GALLIUM_DRIVER"] = "d3d12"
    os.environ["MESA_D3D12_DEFAULT_ADAPTER_NAME"] = "NVIDIA"
    os.environ["GTK_IM_MODULE"] = "fcitx"
    os.environ["QT_IM_MODULE"] = "fcitx"
    os.environ["XMODIFIERS"] = "@im=fcitx"
    os.environ["SDL_IM_MODULE"] = "fcitx"
    if shutil.which("fcitx5"):
        running = subprocess.run(["pgrep", "-u", str(os.getuid()), "-x", "fcitx5"], capture_output=True).returncode == 0
        if not running:
            subprocess.Popen(
                ["fcitx5", "-d", "--disable=waylandim"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
            )
            time.sleep(0.4)


def main():
    try:
        checks, network = inspect()
    except Exception:
        checks = {"preflight_read_failed": False}
        network = {"status": "not_checked"}
    result = {"ready": all(checks.values()), "checks": checks, "network": network}
    if len(sys.argv) == 1 or sys.argv[1] == "--check":
        print(json.dumps(result))
        return int(not result["ready"])
    if not result["ready"]:
        print(json.dumps(result), file=sys.stderr)
        return 1
    apply_us_runtime_env(network.get("timezone", "America/Los_Angeles"))
    if sys.argv[1] == "--chrome":
        ensure_gui_ime_and_gpu()
        os.execv("/usr/bin/google-chrome-stable", [
            "google-chrome-stable",
            "--ozone-platform=x11",
            "--gtk-version=3",
            "--lang=en-US",
            "--accept-lang=en-US,en",
            *sys.argv[2:],
        ])
    if sys.argv[1] == "--desktop":
        executable = "/usr/lib/claude-desktop/claude-desktop"
        if not Path(executable).is_file():
            print('{"error":"claude_desktop_not_installed"}', file=sys.stderr)
            return 1
        os.environ["BROWSER"] = "/usr/local/bin/sandbox-browser"
        ensure_gui_ime_and_gpu()
        os.execv(executable, [
            executable,
            "--ozone-platform=x11",
            "--gtk-version=3",
            "--lang=en-US",
            "--password-store=gnome-libsecret",
            "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
            *sys.argv[2:],
        ])
    if sys.argv[1] == "--claude":
        os.environ["BROWSER"] = "/usr/local/bin/sandbox-browser"
        executable = "/opt/claude/bin/claude"
        if not Path(executable).is_file():
            print('{"error":"claude_binary_not_installed"}', file=sys.stderr)
            return 1
        os.execv(executable, [executable, *sys.argv[2:]])
    return 2


if __name__ == "__main__":
    sys.exit(main())
