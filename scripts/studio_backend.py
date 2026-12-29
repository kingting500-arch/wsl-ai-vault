"""Fast, non-intrusive backend helper for Claude Sandbox Studio."""
from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_LAUNCHER = ROOT / "runtime" / "launcher"
EGRESS_CACHE = RUNTIME_LAUNCHER / "egress_cache.json"
UPDATE_CACHE = RUNTIME_LAUNCHER / "update_cache.json"
QUOTA_CACHE = RUNTIME_LAUNCHER / "quota_cache.json"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def phoenix_now_str(tz_name: str = "America/Los_Angeles") -> str:
    try:
        from zoneinfo import ZoneInfo
        now = datetime.datetime.now(ZoneInfo(tz_name))
        offset = now.utcoffset()
        hrs = int(offset.total_seconds() // 3600) if offset is not None else -8
        sign = "+" if hrs >= 0 else ""
        return now.strftime(f"%Y-%m-%d %H:%M %Z (UTC{sign}{hrs})")
    except Exception:
        # Fallback for Windows without tzdata package: approximate US Pacific PST/PDT
        utc_now = datetime.datetime.now(datetime.timezone.utc)
        offset_h = -7 if 3 < utc_now.month < 11 else -8
        label = "PDT" if offset_h == -7 else "PST"
        tz = datetime.timezone(datetime.timedelta(hours=offset_h), name=label)
        return utc_now.astimezone(tz).strftime(f"%Y-%m-%d %H:%M {label} (UTC{offset_h})")


def is_wsl_running() -> bool:
    try:
        res = subprocess.run(
            ["wsl.exe", "--list", "--running", "--quiet"],
            capture_output=True,
            timeout=4,
            creationflags=NO_WINDOW,
        )
        text = res.stdout.decode("utf-16-le", errors="ignore").replace("\x00", "").replace("\ufeff", "")
        names = [line.strip().lstrip("\ufeff") for line in text.splitlines() if line.strip()]
        return "claude-az" in names
    except Exception:
        return False


def query_host_gpu() -> dict:
    smi = shutil.which("nvidia-smi") or r"C:\Windows\System32\nvidia-smi.exe"
    try:
        res = subprocess.run(
            [
                smi,
                "--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=3,
            creationflags=NO_WINDOW,
        )
        if res.returncode == 0 and res.stdout.strip():
            parts = [p.strip() for p in res.stdout.splitlines()[0].split(",")]
            if len(parts) >= 5:
                used = int(float(parts[1]))
                total = max(1, int(float(parts[2])))
                return {
                    "online": True,
                    "name": parts[0].replace("NVIDIA GeForce ", ""),
                    "used_mb": used,
                    "total_mb": total,
                    "pct": round(used * 100.0 / total, 1),
                    "util_pct": int(float(parts[3])),
                    "temp_c": int(float(parts[4])),
                }
    except Exception:
        pass
    return {"online": False, "name": "GPU Unavailable", "used_mb": 0, "total_mb": 16376, "pct": 0.0, "util_pct": 0, "temp_c": 0}


def http_get_json(url: str, headers: dict | None = None, timeout: float = 1.2) -> dict | None:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(url, headers=headers or {})
        with opener.open(req, timeout=timeout) as resp:
            if resp.status == 200:
                return json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        return None
    return None


def query_host_services() -> dict:
    gateway_online = False
    bind_host = ""
    try:
        cfg_path = ROOT / "config" / "host.wsl.local.json"
        tok_path = ROOT / "config" / "bridge.token"
        if cfg_path.exists() and tok_path.exists():
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            bind_host = cfg.get("bind_host", "")
            token = tok_path.read_text(encoding="ascii").strip()
            if bind_host:
                data = http_get_json(
                    f"http://{bind_host}:18100/v1/health",
                    headers={"X-Bridge-Token": token},
                    timeout=2.5,
                )
                gateway_online = bool(data and data.get("exchange_mode") == "wsl")
    except Exception:
        gateway_online = False

    comfy_online = False
    comfy_busy = False
    stats = http_get_json("http://127.0.0.1:8188/system_stats", timeout=0.35)
    if stats and isinstance(stats.get("system"), dict):
        comfy_online = True
        q = http_get_json("http://127.0.0.1:8188/queue", timeout=0.9)
        if q and (q.get("queue_running") or q.get("queue_pending")):
            comfy_busy = True

    return {
        "gateway_online": gateway_online,
        "gateway_host": bind_host,
        "comfy_online": comfy_online,
        "comfy_busy": comfy_busy,
    }


def query_wsl_internals(force_egress: bool) -> dict:
    info = {
        "ram_used_mb": 0,
        "ram_total_mb": 20480,
        "boot_id": "",
        "projects": ["/home/dev/workspace"],
        "inbox_count": 0,
        "outbox_count": 0,
        "desktop_installed": "",
        "desktop_apt_candidate": "",
        "desktop_running": False,
        "cli_installed": "",
        "cli_running": False,
        "preflight": None,
    }
    probe_sh = r"""python3 - <<'PY'
import json, os, re, subprocess
from pathlib import Path

mem = {}
for line in Path("/proc/meminfo").read_text().splitlines():
    if ":" in line:
        k, v = line.split(":", 1)
        mem[k.strip()] = int(v.strip().split()[0])
total_mb = mem.get("MemTotal", 0) // 1024
avail_mb = mem.get("MemAvailable", 0) // 1024
used_mb = max(0, total_mb - avail_mb)

boot_id = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
ws = Path("/home/dev/workspace")
projects = ["/home/dev/workspace"]
if ws.is_dir():
    for child in sorted(ws.iterdir()):
        if child.is_dir() and not child.name.startswith(".") and child.name not in ("io", "projects"):
            projects.append(str(child))
    proj_root = ws / "projects"
    if proj_root.is_dir():
        for child in sorted(proj_root.iterdir()):
            if child.is_dir() and not child.name.startswith("."):
                projects.append(str(child))

inbox = ws / "io" / "inbox"
outbox = ws / "io" / "outbox"
in_cnt = sum(1 for x in inbox.iterdir() if not x.name.startswith(".")) if inbox.is_dir() else 0
out_cnt = sum(1 for x in outbox.iterdir() if not x.name.startswith(".")) if outbox.is_dir() else 0

desktop_installed = ""
desktop_apt_candidate = ""
try:
    pol = subprocess.run(["apt-cache", "policy", "claude-desktop"], capture_output=True, text=True, timeout=2)
    for ln in pol.stdout.splitlines():
        s = ln.strip()
        if s.startswith("Installed:"):
            v = s.split(":", 1)[1].strip()
            if v and v != "(none)":
                desktop_installed = v
        elif s.startswith("Candidate:"):
            v = s.split(":", 1)[1].strip()
            if v and v != "(none)":
                desktop_apt_candidate = v
except Exception:
    pass

desktop_running = subprocess.run(["pgrep", "-x", "claude-desktop"], capture_output=True).returncode == 0
cli_running = subprocess.run(["pgrep", "-f", "[/]opt/claude/bin/claude"], capture_output=True).returncode == 0

cli_installed = ""
cli_bin = Path("/opt/claude/bin/claude")
cli_cache = Path("/tmp/sandbox-cli-ver.json")
if cli_bin.is_file():
    st = cli_bin.stat()
    sig = f"{int(st.st_mtime_ns)}:{st.st_size}"
    try:
        if cli_cache.is_file():
            c = json.loads(cli_cache.read_text())
            if c.get("sig") == sig:
                cli_installed = c.get("ver", "")
    except Exception:
        pass
    if not cli_installed:
        try:
            r = subprocess.run([str(cli_bin), "--version"], capture_output=True, text=True, timeout=3)
            m = re.search(r"([0-9]+\.[0-9]+\.[0-9]+)", r.stdout or "")
            if m:
                cli_installed = m.group(1)
                try:
                    cli_cache.write_text(json.dumps({"sig": sig, "ver": cli_installed}))
                except Exception:
                    pass
        except Exception:
            pass

print(json.dumps({
    "ram_used_mb": used_mb,
    "ram_total_mb": total_mb,
    "boot_id": boot_id,
    "projects": projects,
    "inbox_count": in_cnt,
    "outbox_count": out_cnt,
    "desktop_installed": desktop_installed,
    "desktop_apt_candidate": desktop_apt_candidate,
    "desktop_running": desktop_running,
    "cli_installed": cli_installed,
    "cli_running": cli_running,
}))
PY
"""
    try:
        res = subprocess.run(
            ["wsl.exe", "-d", "claude-az", "-u", "dev", "--exec", "bash", "-s"],
            input=probe_sh.encode("utf-8"),
            capture_output=True,
            timeout=5,
            creationflags=NO_WINDOW,
        )
        if res.returncode == 0 and res.stdout.strip():
            info.update(json.loads(res.stdout.decode("utf-8", errors="replace").strip()))
    except Exception:
        pass

    RUNTIME_LAUNCHER.mkdir(parents=True, exist_ok=True)
    cached = None
    now = time.time()
    if not force_egress and EGRESS_CACHE.exists():
        try:
            c = json.loads(EGRESS_CACHE.read_text(encoding="utf-8"))
            if c.get("boot_id") == info["boot_id"] and (now - c.get("ts", 0)) < 60:
                cached = c.get("preflight")
        except Exception:
            cached = None

    if cached is not None:
        info["preflight"] = cached
    else:
        try:
            pf = subprocess.run(
                ["wsl.exe", "-d", "claude-az", "-u", "dev", "--exec", "/usr/local/bin/sandbox-preflight", "--check"],
                capture_output=True,
                timeout=18,
                creationflags=NO_WINDOW,
            )
            raw = (pf.stdout or pf.stderr).decode("utf-8", errors="replace").strip()
            if raw:
                pf_data = json.loads(raw.splitlines()[-1])
                info["preflight"] = pf_data
                EGRESS_CACHE.write_text(
                    json.dumps({"ts": now, "boot_id": info["boot_id"], "preflight": pf_data}),
                    encoding="utf-8",
                )
        except Exception:
            pass
    return info


def _parse_ver_tuple(ver: str) -> tuple[int, ...]:
    nums = re.findall(r"[0-9]+", ver or "")
    return tuple(int(n) for n in nums) if nums else ()


def _is_newer(installed: str, candidate: str) -> bool:
    if not installed or not candidate or installed == candidate:
        return False
    ti, tc = _parse_ver_tuple(installed), _parse_ver_tuple(candidate)
    if ti and tc:
        return tc > ti
    return candidate != installed


def _load_update_cache() -> dict:
    if UPDATE_CACHE.exists():
        try:
            return json.loads(UPDATE_CACHE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _save_update_cache(data: dict) -> None:
    RUNTIME_LAUNCHER.mkdir(parents=True, exist_ok=True)
    UPDATE_CACHE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _load_quota_cache() -> dict:
    if QUOTA_CACHE.exists():
        try:
            d = json.loads(QUOTA_CACHE.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return d
        except Exception:
            pass
    return {}


def _save_quota_cache(data: dict) -> None:
    RUNTIME_LAUNCHER.mkdir(parents=True, exist_ok=True)
    QUOTA_CACHE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _probe_wsl_quota_passive(known_paths: list[str], full_scan: bool) -> dict | None:
    """Read-only inspection of Chromium HTTP disk cache inside claude-az.

    Never sends network requests, never touches cookies/tokens, never writes to WSL.
    """
    probe_py = r"""
import ctypes, ctypes.util, datetime, gzip, json, os, struct, sys
from pathlib import Path

cfg = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {}
known_paths = cfg.get("known_paths") or []
full_scan = bool(cfg.get("full_scan", True))

EOF_MAGIC = struct.pack("<Q", 0xf4fa6f45970d41d8)
CACHE_DIRS = [
    ("Claude Desktop", Path("/home/dev/.config/Claude/Cache/Cache_Data")),
    ("Chrome", Path("/home/dev/.cache/google-chrome/Default/Cache/Cache_Data")),
    ("Chrome", Path("/home/dev/.cache/google-chrome/Profile 1/Cache/Cache_Data")),
]

_zstd_lib = None
_brotli_lib = None

def decompress_body(body: bytes, enc: str) -> bytes | None:
    global _zstd_lib, _brotli_lib
    if body.startswith(b"{"):
        return body
    if body.startswith(b"\x1f\x8b") or "gzip" in enc:
        try:
            return gzip.decompress(body)
        except Exception:
            return None
    if body.startswith(b"\x28\xb5\x2f\xfd") or "zstd" in enc:
        try:
            if _zstd_lib is None:
                lp = ctypes.util.find_library("zstd")
                if not lp:
                    return None
                _zstd_lib = ctypes.CDLL(lp)
                _zstd_lib.ZSTD_decompress.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t]
                _zstd_lib.ZSTD_decompress.restype = ctypes.c_size_t
                _zstd_lib.ZSTD_isError.argtypes = [ctypes.c_size_t]
                _zstd_lib.ZSTD_isError.restype = ctypes.c_uint
            dst = ctypes.create_string_buffer(262144)
            n = _zstd_lib.ZSTD_decompress(dst, 262144, body, len(body))
            if not _zstd_lib.ZSTD_isError(n):
                return dst.raw[:n]
        except Exception:
            return None
    if "br" in enc:
        try:
            if _brotli_lib is None:
                lp = ctypes.util.find_library("brotlidec")
                if not lp:
                    return None
                _brotli_lib = ctypes.CDLL(lp)
                _brotli_lib.BrotliDecoderDecompress.argtypes = [
                    ctypes.c_size_t, ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t), ctypes.c_void_p
                ]
                _brotli_lib.BrotliDecoderDecompress.restype = ctypes.c_int
            out_len = ctypes.c_size_t(262144)
            out_buf = ctypes.create_string_buffer(262144)
            rc = _brotli_lib.BrotliDecoderDecompress(len(body), body, ctypes.byref(out_len), out_buf)
            if rc == 1:
                return out_buf.raw[:out_len.value]
        except Exception:
            return None
    return None

def parse_iso_epoch(val):
    if not val or not isinstance(val, str):
        return None
    try:
        s = val.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        return datetime.datetime.fromisoformat(s).timestamp()
    except Exception:
        return None

def parse_cache_file(fpath: str, src_name: str):
    try:
        st = os.stat(fpath)
        if not (128 < st.st_size < 65536):
            return None
        with open(fpath, "rb") as f:
            head = f.read(280)
            if len(head) < 48:
                return None
            magic, ver, key_len, _, _ = struct.unpack("<QIIII", head[:24])
            if magic != 0xfcfb6d1ba7725c30 or key_len <= 0 or key_len > 240:
                return None
            key = head[24:24 + key_len]
            if b"/api/organizations/" not in key or b"/usage" not in key:
                return None
            f.seek(0)
            data = f.read()
        eof1 = data.find(EOF_MAGIC, 24 + key_len)
        if eof1 == -1:
            return None
        body = data[24 + key_len : eof1]
        enc = ""
        eof0 = data.rfind(EOF_MAGIC)
        if eof0 > eof1 and eof0 + 20 <= len(data):
            _, _, sz0 = struct.unpack("<III", data[eof0 + 8 : eof0 + 20])
            if 0 < sz0 <= eof0:
                hdr = data[eof0 - sz0 : eof0]
                for seg in hdr.split(b"\x00"):
                    sl = seg.lower()
                    if sl.startswith(b"content-encoding:"):
                        enc = sl.split(b":", 1)[1].strip().decode("ascii", "ignore")
                        break
        dec = decompress_body(body, enc)
        if not dec:
            return None
        obj = json.loads(dec.decode("utf-8"))
        if not isinstance(obj, dict) or ("five_hour" not in obj and "seven_day" not in obj):
            return None
        fh = obj.get("five_hour") if isinstance(obj.get("five_hour"), dict) else {}
        sd = obj.get("seven_day") if isinstance(obj.get("seven_day"), dict) else {}
        return {
            "path": fpath,
            "source": src_name,
            "fetched_at": float(st.st_mtime),
            "five_hour_resets_at": parse_iso_epoch(fh.get("resets_at")),
            "five_hour_util": float(fh["utilization"]) if fh.get("utilization") is not None else None,
            "seven_day_resets_at": parse_iso_epoch(sd.get("resets_at")),
            "seven_day_util": float(sd["utilization"]) if sd.get("utilization") is not None else None,
        }
    except Exception:
        return None

def source_for_path(fpath: str) -> str:
    return "Chrome" if "google-chrome" in fpath else "Claude Desktop"

hits = []
seen = set()

for kp in known_paths:
    if not isinstance(kp, str) or kp in seen:
        continue
    if not (kp.startswith("/home/dev/.config/Claude/Cache/Cache_Data/") or kp.startswith("/home/dev/.cache/google-chrome/")):
        continue
    seen.add(kp)
    rec = parse_cache_file(kp, source_for_path(kp))
    if rec:
        hits.append(rec)

if full_scan or not hits:
    candidates = []
    for src_name, d in CACHE_DIRS:
        if not d.is_dir():
            continue
        try:
            with os.scandir(d) as it:
                for entry in it:
                    if not entry.name.endswith("_0"):
                        continue
                    try:
                        st = entry.stat()
                        if 128 < st.st_size < 65536:
                            candidates.append((st.st_mtime, src_name, entry.path))
                    except OSError:
                        pass
        except OSError:
            pass
    candidates.sort(reverse=True)
    for _, src_name, fpath in candidates[:220]:
        if fpath in seen:
            continue
        seen.add(fpath)
        rec = parse_cache_file(fpath, src_name)
        if rec:
            hits.append(rec)
            if len(hits) >= 6:
                break

if not hits:
    print(json.dumps({"found": False}))
else:
    hits.sort(key=lambda r: r["fetched_at"], reverse=True)
    best = hits[0]
    best["found"] = True
    best["known_paths"] = [r["path"] for r in hits[:8]]
    best.pop("path", None)
    print(json.dumps(best))
"""
    try:
        arg_json = json.dumps({"known_paths": known_paths[:8], "full_scan": full_scan})
        res = subprocess.run(
            ["wsl.exe", "-d", "claude-az", "-u", "dev", "--exec", "python3", "-", arg_json],
            input=probe_py.encode("utf-8"),
            capture_output=True,
            timeout=5,
            creationflags=NO_WINDOW,
        )
        if res.returncode == 0 and res.stdout.strip():
            return json.loads(res.stdout.decode("utf-8", errors="replace").strip().splitlines()[-1])
    except Exception:
        pass
    return None


def resolve_quota_telemetry(wsl_running: bool, force_quota: bool) -> dict:
    cached = _load_quota_cache()
    now = time.time()
    checked_at = float(cached.get("checked_at") or 0.0)
    full_scan_at = float(cached.get("full_scan_at") or 0.0)
    known_paths = [p for p in (cached.get("known_paths") or []) if isinstance(p, str)]

    if wsl_running:
        need_full = force_quota or (not known_paths) or ((now - full_scan_at) >= 180.0)
        need_fast = need_full or ((now - checked_at) >= 12.0) or (not cached.get("available"))
        if need_fast:
            probed = _probe_wsl_quota_passive(known_paths, need_full)
            cached["checked_at"] = now
            if need_full:
                cached["full_scan_at"] = now
            if probed and probed.get("found"):
                merged_paths: list[str] = []
                for p in (probed.get("known_paths") or []) + known_paths:
                    if isinstance(p, str) and p not in merged_paths:
                        merged_paths.append(p)
                cached["known_paths"] = merged_paths[:8]

                new_fetched = float(probed.get("fetched_at") or 0.0)
                old_fetched = float(cached.get("fetched_at") or 0.0)
                if new_fetched >= old_fetched or not cached.get("available"):
                    cached["available"] = True
                    cached["five_hour_resets_at"] = probed.get("five_hour_resets_at")
                    cached["five_hour_util"] = probed.get("five_hour_util")
                    cached["seven_day_resets_at"] = probed.get("seven_day_resets_at")
                    cached["seven_day_util"] = probed.get("seven_day_util")
                    cached["fetched_at"] = new_fetched
                    cached["source"] = probed.get("source") or "Claude Desktop"
            try:
                _save_quota_cache(cached)
            except Exception:
                pass

    return {
        "available": bool(cached.get("available", False)),
        "five_hour_resets_at": cached.get("five_hour_resets_at"),
        "five_hour_util": cached.get("five_hour_util"),
        "seven_day_resets_at": cached.get("seven_day_resets_at"),
        "seven_day_util": cached.get("seven_day_util"),
        "fetched_at": cached.get("fetched_at"),
        "source": cached.get("source", ""),
    }


def _ensure_preflight_ready() -> tuple[bool, str]:
    if not is_wsl_running():
        return False, "沙箱当前处于休眠状态，请先点击「唤醒」或启动任意入口后再执行更新。"
    try:
        pf = subprocess.run(
            ["wsl.exe", "-d", "claude-az", "-u", "dev", "--exec", "/usr/local/bin/sandbox-preflight", "--check"],
            capture_output=True,
            timeout=20,
            creationflags=NO_WINDOW,
        )
        raw = (pf.stdout or pf.stderr).decode("utf-8", errors="replace").strip()
        if raw:
            pf_data = json.loads(raw.splitlines()[-1])
            if pf_data.get("ready"):
                return True, ""
            failed = [k for k, v in (pf_data.get("checks") or {}).items() if not v]
            return False, "安全门禁未全部通过，已中止联网更新（未过项：" + ", ".join(failed) + "）。"
    except Exception as exc:
        return False, f"执行安全门禁检查失败：{exc}"
    return False, "安全门禁检查未通过，已中止联网更新。"


def cmd_telemetry(force_egress: bool, force_quota: bool = False) -> int:
    net_cfg = json.loads((ROOT / "config" / "network.json").read_text(encoding="utf-8"))
    running = is_wsl_running()
    gpu = query_host_gpu()
    services = query_host_services()
    wsl_info = query_wsl_internals(force_egress) if running else None
    quota = resolve_quota_telemetry(running, force_quota or force_egress)

    egress = {
        "expected_ip": net_cfg.get("expected_egress", "203.0.113.10"),
        "observed_ip": "",
        "location": f"{net_cfg.get('city', 'Los Angeles')}, {net_cfg.get('region', 'California')} ({net_cfg.get('country', 'US')})",
        "isp": net_cfg.get("isp", "Example Residential ISP"),
        "timezone": net_cfg.get("timezone", "America/Los_Angeles"),
        "phoenix_time": phoenix_now_str(net_cfg.get("timezone", "America/Los_Angeles")),
        "latency_ms": None,
        "ready": False,
        "gates_passed": 0,
        "gates_total": 10,
        "checks": {},
    }
    if wsl_info and wsl_info.get("preflight"):
        pf = wsl_info["preflight"]
        checks = pf.get("checks", {})
        net = pf.get("network", {})
        egress["ready"] = bool(pf.get("ready"))
        egress["checks"] = checks
        egress["gates_passed"] = sum(1 for v in checks.values() if v is True)
        egress["gates_total"] = len(checks)
        egress["observed_ip"] = net.get("observed_ip", egress["expected_ip"] if egress["ready"] else "")
        egress["latency_ms"] = net.get("latency_ms")

    ucache = _load_update_cache()
    d_inst = (wsl_info or {}).get("desktop_installed") or ucache.get("desktop_installed", "")
    d_cand = (wsl_info or {}).get("desktop_apt_candidate") or ucache.get("desktop_candidate", "")
    c_inst = (wsl_info or {}).get("cli_installed") or ucache.get("cli_installed", "")
    c_cand = ucache.get("cli_candidate", "")
    updates = {
        "desktop_installed": d_inst,
        "desktop_candidate": d_cand,
        "desktop_update_available": _is_newer(d_inst, d_cand),
        "desktop_running": bool((wsl_info or {}).get("desktop_running", False)),
        "cli_installed": c_inst,
        "cli_candidate": c_cand,
        "cli_update_available": _is_newer(c_inst, c_cand),
        "cli_running": bool((wsl_info or {}).get("cli_running", False)),
        "checked_at": ucache.get("checked_at", ""),
    }

    fast_path_ready = bool(running and services["gateway_online"] and egress["ready"])
    payload = {
        "timestamp": time.time(),
        "wsl_running": running,
        "fast_path_ready": fast_path_ready,
        "egress": egress,
        "gpu": gpu,
        "services": services,
        "updates": updates,
        "quota": quota,
        "wsl": {
            "ram_used_mb": wsl_info["ram_used_mb"] if wsl_info else 0,
            "ram_total_mb": wsl_info["ram_total_mb"] if wsl_info else 20480,
            "projects": wsl_info["projects"] if wsl_info else ["/home/dev/workspace"],
            "inbox_count": wsl_info["inbox_count"] if wsl_info else 0,
            "outbox_count": wsl_info["outbox_count"] if wsl_info else 0,
        },
    }
    print(json.dumps(payload, ensure_ascii=False))
    return 0


def cmd_check_updates() -> int:
    ok, err = _ensure_preflight_ready()
    if not ok:
        print(json.dumps({"ok": False, "error": err}, ensure_ascii=False))
        return 1

    check_sh = r"""set -e
DEBIAN_FRONTEND=noninteractive apt-get update -qq >/dev/null
python3 - <<'PY'
import json, re, subprocess
from pathlib import Path

d_inst, d_cand = "", ""
pol = subprocess.run(["apt-cache", "policy", "claude-desktop"], capture_output=True, text=True, timeout=10)
for ln in pol.stdout.splitlines():
    s = ln.strip()
    if s.startswith("Installed:"):
        v = s.split(":", 1)[1].strip()
        if v and v != "(none)":
            d_inst = v
    elif s.startswith("Candidate:"):
        v = s.split(":", 1)[1].strip()
        if v and v != "(none)":
            d_cand = v

c_inst = ""
if Path("/opt/claude/bin/claude").is_file():
    r = subprocess.run(["/opt/claude/bin/claude", "--version"], capture_output=True, text=True, timeout=5)
    m = re.search(r"([0-9]+\.[0-9]+\.[0-9]+)", r.stdout or "")
    if m:
        c_inst = m.group(1)

c_cand = ""
c_err = ""
r2 = subprocess.run(
    ["curl", "--noproxy", "*", "-4fsS", "--connect-timeout", "10", "--max-time", "20",
     "https://downloads.claude.ai/claude-code-releases/latest"],
    capture_output=True, text=True, timeout=25,
)
if r2.returncode == 0 and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", r2.stdout.strip()):
    c_cand = r2.stdout.strip()
else:
    c_err = (r2.stderr or "").strip()[:160]

d_run = subprocess.run(["pgrep", "-x", "claude-desktop"], capture_output=True).returncode == 0
c_run = subprocess.run(["pgrep", "-f", "[/]opt/claude/bin/claude"], capture_output=True).returncode == 0

print(json.dumps({
    "desktop_installed": d_inst,
    "desktop_candidate": d_cand,
    "desktop_running": d_run,
    "cli_installed": c_inst,
    "cli_candidate": c_cand,
    "cli_running": c_run,
    "cli_check_error": c_err,
}))
PY
"""
    try:
        res = subprocess.run(
            ["wsl.exe", "-d", "claude-az", "-u", "root", "--cd", "/", "--exec", "bash", "-s"],
            input=check_sh.encode("utf-8"),
            capture_output=True,
            timeout=90,
            creationflags=NO_WINDOW,
        )
        if res.returncode != 0 or not res.stdout.strip():
            msg = (res.stderr or res.stdout).decode("utf-8", errors="replace").strip()[-240:]
            print(json.dumps({"ok": False, "error": f"检查更新失败：{msg}"}, ensure_ascii=False))
            return 1
        data = json.loads(res.stdout.decode("utf-8", errors="replace").strip().splitlines()[-1])
        data["desktop_update_available"] = _is_newer(data["desktop_installed"], data["desktop_candidate"])
        data["cli_update_available"] = _is_newer(data["cli_installed"], data["cli_candidate"])
        data["checked_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        _save_update_cache(data)
        print(json.dumps({"ok": True, **data}, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": f"检查更新异常：{exc}"}, ensure_ascii=False))
        return 1


def cmd_upgrade_desktop(close_running: bool) -> int:
    ok, err = _ensure_preflight_ready()
    if not ok:
        print(json.dumps({"ok": False, "error": err}, ensure_ascii=False))
        return 1

    flag = "1" if close_running else "0"
    upgrade_sh = f"""set -e
CLOSE_RUNNING="{flag}"
BEFORE=$(dpkg-query -W -f='${{Version}}' claude-desktop 2>/dev/null || true)
if pgrep -x claude-desktop >/dev/null 2>&1; then
  if [ "$CLOSE_RUNNING" != "1" ]; then
    echo '{{"ok":false,"code":"running","error":"检测到 Claude Desktop 正在运行，请先关闭窗口或确认自动关闭后再升级。"}}'
    exit 0
  fi
  pkill -TERM -x claude-desktop || true
  for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16; do
    if ! pgrep -x claude-desktop >/dev/null 2>&1; then
      break
    fi
    sleep 0.5
  done
  if pgrep -x claude-desktop >/dev/null 2>&1; then
    echo '{{"ok":false,"code":"still_running","error":"Claude Desktop 未能在 8 秒内退出，请手动关闭窗口后再试。"}}'
    exit 0
  fi
  pkill -TERM -f '[/]usr/lib/claude-desktop/resources/cowork-linux-helper' || true
  sleep 0.3
fi
DEBIAN_FRONTEND=noninteractive apt-get update -qq >/dev/null
DEBIAN_FRONTEND=noninteractive apt-get install -y --only-upgrade claude-desktop >/tmp/claude-desktop-upgrade.log 2>&1
AFTER=$(dpkg-query -W -f='${{Version}}' claude-desktop 2>/dev/null || true)
python3 - "$BEFORE" "$AFTER" <<'PY'
import json, sys
before, after = sys.argv[1], sys.argv[2]
print(json.dumps({{
    "ok": True,
    "before": before,
    "after": after,
    "changed": before != after,
}}))
PY
"""
    try:
        res = subprocess.run(
            ["wsl.exe", "-d", "claude-az", "-u", "root", "--cd", "/", "--exec", "bash", "-s"],
            input=upgrade_sh.encode("utf-8"),
            capture_output=True,
            timeout=300,
            creationflags=NO_WINDOW,
        )
        raw = res.stdout.decode("utf-8", errors="replace").strip()
        if res.returncode != 0 or not raw:
            tail = (res.stderr or res.stdout).decode("utf-8", errors="replace").strip()[-280:]
            print(json.dumps({"ok": False, "error": f"APT 升级失败：{tail}"}, ensure_ascii=False))
            return 1
        out = json.loads(raw.splitlines()[-1])
        if out.get("ok"):
            uc = _load_update_cache()
            uc["desktop_installed"] = out.get("after", "")
            uc["desktop_candidate"] = out.get("after", "")
            uc["desktop_update_available"] = False
            uc["checked_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            _save_update_cache(uc)
        print(json.dumps(out, ensure_ascii=False))
        return 0 if out.get("ok") else 1
    except Exception as exc:
        print(json.dumps({"ok": False, "error": f"升级异常：{exc}"}, ensure_ascii=False))
        return 1


def cmd_upgrade_cli(close_running: bool) -> int:
    ok, err = _ensure_preflight_ready()
    if not ok:
        print(json.dumps({"ok": False, "error": err}, ensure_ascii=False))
        return 1

    flag = "1" if close_running else "0"
    upgrade_sh = rf"""set -e
CLOSE_RUNNING="{flag}"
if pgrep -f '[/]opt/claude/bin/claude' >/dev/null 2>&1; then
  if [ "$CLOSE_RUNNING" != "1" ]; then
    echo '{{"ok":false,"code":"running","error":"检测到 Claude Code 终端正在运行，请先退出当前终端会话后再更新 CLI。"}}'
    exit 0
  fi
  pkill -TERM -f '[/]opt/claude/bin/claude' || true
  for i in 1 2 3 4 5 6 7 8 9 10; do
    if ! pgrep -f '[/]opt/claude/bin/claude' >/dev/null 2>&1; then
      break
    fi
    sleep 0.5
  done
  if pgrep -f '[/]opt/claude/bin/claude' >/dev/null 2>&1; then
    echo '{{"ok":false,"code":"still_running","error":"Claude Code 进程未在 5 秒内退出，请手动关闭终端后再试。"}}'
    exit 0
  fi
fi
python3 - <<'PY'
import hashlib, json, os, re, subprocess
from pathlib import Path

base = "https://downloads.claude.ai/claude-code-releases"
target = Path("/opt/claude/bin/claude")
before = ""
if target.is_file():
    r0 = subprocess.run([str(target), "--version"], capture_output=True, text=True, timeout=5)
    m0 = re.search(r"([0-9]+\.[0-9]+\.[0-9]+)", r0.stdout or "")
    if m0:
        before = m0.group(1)

r_ver = subprocess.run(
    ["curl", "--noproxy", "*", "-4fsS", "--connect-timeout", "10", "--max-time", "20", f"{{base}}/latest"],
    capture_output=True, text=True, timeout=25,
)
if r_ver.returncode != 0:
    print(json.dumps({{"ok": False, "error": "获取官方最新 CLI 版本失败：" + (r_ver.stderr or "").strip()[:160]}}))
    raise SystemExit(0)
latest = r_ver.stdout.strip()
if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", latest):
    print(json.dumps({{"ok": False, "error": f"官方版本号格式异常：{{latest}}"}}))
    raise SystemExit(0)

if before == latest:
    print(json.dumps({{"ok": True, "before": before, "after": latest, "changed": False, "sha256": ""}}))
    raise SystemExit(0)

r_man = subprocess.run(
    ["curl", "--noproxy", "*", "-4fsS", "--connect-timeout", "10", "--max-time", "25", f"{{base}}/{{latest}}/manifest.json"],
    capture_output=True, text=True, timeout=30,
)
if r_man.returncode != 0:
    print(json.dumps({{"ok": False, "error": "获取官方 manifest.json 失败。"}}))
    raise SystemExit(0)
expected_sha = json.loads(r_man.stdout)["platforms"]["linux-x64"]["checksum"]

tmp_bin = Path("/opt/claude/bin/.claude.new")
tmp_bin.parent.mkdir(parents=True, exist_ok=True)
if tmp_bin.exists():
    tmp_bin.unlink()

dl_url = f"{{base}}/{{latest}}/linux-x64/claude"
r_dl = subprocess.run(
    ["curl", "--noproxy", "*", "-4fsSL", "--connect-timeout", "15", "--max-time", "240", "-o", str(tmp_bin), dl_url],
    capture_output=True, text=True, timeout=260,
)
if r_dl.returncode != 0 or not tmp_bin.is_file():
    if tmp_bin.exists():
        tmp_bin.unlink()
    print(json.dumps({{"ok": False, "error": "下载官方 Claude Code 二进制失败：" + (r_dl.stderr or "").strip()[:160]}}))
    raise SystemExit(0)

h = hashlib.sha256()
with tmp_bin.open("rb") as f:
    for chunk in iter(lambda: f.read(1024 * 1024), b""):
        h.update(chunk)
digest = h.hexdigest()
if digest != expected_sha:
    tmp_bin.unlink(missing_ok=True)
    print(json.dumps({{"ok": False, "error": "官方二进制 SHA-256 校验不匹配，已中止替换。"}}))
    raise SystemExit(0)

os.chmod(tmp_bin, 0o755)
os.replace(tmp_bin, target)
Path("/tmp/sandbox-cli-ver.json").unlink(missing_ok=True)

r_after = subprocess.run([str(target), "--version"], capture_output=True, text=True, timeout=5)
m_after = re.search(r"([0-9]+\.[0-9]+\.[0-9]+)", r_after.stdout or "")
after = m_after.group(1) if m_after else latest
print(json.dumps({{
    "ok": True,
    "before": before,
    "after": after,
    "changed": before != after,
    "sha256": digest,
    "source": dl_url,
}}))
PY
"""
    try:
        res = subprocess.run(
            ["wsl.exe", "-d", "claude-az", "-u", "root", "--cd", "/", "--exec", "bash", "-s"],
            input=upgrade_sh.encode("utf-8"),
            capture_output=True,
            timeout=300,
            creationflags=NO_WINDOW,
        )
        raw = res.stdout.decode("utf-8", errors="replace").strip()
        if res.returncode != 0 or not raw:
            tail = (res.stderr or res.stdout).decode("utf-8", errors="replace").strip()[-280:]
            print(json.dumps({"ok": False, "error": f"CLI 更新失败：{tail}"}, ensure_ascii=False))
            return 1
        out = json.loads(raw.splitlines()[-1])
        if out.get("ok"):
            uc = _load_update_cache()
            uc["cli_installed"] = out.get("after", "")
            uc["cli_candidate"] = out.get("after", "")
            uc["cli_update_available"] = False
            uc["checked_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            _save_update_cache(uc)
            if out.get("changed") and out.get("sha256"):
                try:
                    (ROOT / "validation" / "claude-download.json").write_text(
                        json.dumps({
                            "version": out["after"],
                            "source": out.get("source", ""),
                            "sha256": out["sha256"],
                            "manifest_match": True,
                            "updated_via": "studio_backend_upgrade_cli",
                            "updated_at": datetime.datetime.now().isoformat(timespec="seconds"),
                        }, indent=2),
                        encoding="utf-8",
                    )
                except Exception:
                    pass
        print(json.dumps(out, ensure_ascii=False))
        return 0 if out.get("ok") else 1
    except Exception as exc:
        print(json.dumps({"ok": False, "error": f"CLI 升级异常：{exc}"}, ensure_ascii=False))
        return 1


def cmd_create_project(name: str) -> int:
    clean = name.strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,50}", clean):
        print(json.dumps({"ok": False, "error": "项目名称请使用纯英文、数字、下划线或连字符（避免中文路径暴露）。"}, ensure_ascii=False))
        return 1
    target = f"/home/dev/workspace/projects/{clean}"
    res = subprocess.run(
        ["wsl.exe", "-d", "claude-az", "-u", "dev", "--exec", "mkdir", "-p", target],
        capture_output=True,
        timeout=8,
        creationflags=NO_WINDOW,
    )
    if res.returncode != 0:
        print(json.dumps({"ok": False, "error": "创建目录失败，请先唤醒沙箱。"}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, "path": target}, ensure_ascii=False))
    return 0


def cmd_stage_inbox(files: list[str]) -> int:
    if not is_wsl_running():
        # Wake WSL quietly so \\wsl.localhost is accessible
        subprocess.run(["wsl.exe", "-d", "claude-az", "-u", "dev", "--exec", "true"], capture_output=True, timeout=15, creationflags=NO_WINDOW)
    inbox = Path(r"\\wsl.localhost\claude-az\home\dev\workspace\io\inbox")
    inbox.mkdir(parents=True, exist_ok=True)
    staged = []
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    for idx, raw_path in enumerate(files):
        src = Path(raw_path)
        if not src.is_file():
            continue
        ext = src.suffix.lower()
        if not re.fullmatch(r"\.[a-z0-9]{1,10}", ext):
            ext = ".bin"
        stem = src.stem
        # Automatically sanitize non-ASCII / Chinese filenames so host naming never leaks into Claude!
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,70}", stem):
            stem = f"asset_{stamp}_{idx + 1:02d}"
        dest_name = f"{stem}{ext}"
        dest = inbox / dest_name
        counter = 1
        while dest.exists():
            dest_name = f"{stem}_{counter}{ext}"
            dest = inbox / dest_name
            counter += 1
        shutil.copy2(src, dest)
        staged.append(dest_name)
    if not staged:
        print(json.dumps({"ok": False, "error": "未找到可投递的有效文件。"}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, "staged": staged}, ensure_ascii=False))
    return 0


def stop_pid_file(pid_file: Path) -> bool:
    if not pid_file.exists():
        return False
    try:
        pid = int(pid_file.read_text(encoding="ascii").strip())
        subprocess.run(["taskkill.exe", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=5, creationflags=NO_WINDOW)
        pid_file.unlink(missing_ok=True)
        return True
    except Exception:
        return False


def cmd_stop_comfy() -> int:
    svc = query_host_services()
    if svc["comfy_busy"]:
        print(json.dumps({"ok": False, "error": "ComfyUI 当前有正在运行的任务，请等待完成后再停止。"}, ensure_ascii=False))
        return 1
    try:
        subprocess.run(
            [str(ROOT / ".host-venv" / "Scripts" / "python.exe"), str(ROOT / "scripts" / "release_comfy_memory.py")],
            capture_output=True,
            timeout=6,
            creationflags=NO_WINDOW,
        )
    except Exception:
        pass
    stopped = stop_pid_file(ROOT / "runtime" / "comfy.pid")
    print(json.dumps({"ok": True, "stopped": stopped}, ensure_ascii=False))
    return 0


def cmd_hibernate() -> int:
    svc = query_host_services()
    if svc["comfy_busy"]:
        print(json.dumps({"ok": False, "error": "当前仍有 GPU 生成任务正在执行，请等待任务结束再休眠。"}, ensure_ascii=False))
        return 1
    stop_pid_file(ROOT / "runtime" / "comfy.pid")
    stop_pid_file(ROOT / "runtime" / "gateway.pid")
    subprocess.run(["wsl.exe", "--terminate", "claude-az"], capture_output=True, timeout=12, creationflags=NO_WINDOW)
    EGRESS_CACHE.unlink(missing_ok=True)
    print(json.dumps({"ok": True}, ensure_ascii=False))
    return 0


def main() -> int:
    if len(sys.argv) < 2:
        return cmd_telemetry(False)
    action = sys.argv[1]
    if action == "telemetry":
        return cmd_telemetry("--verify-egress" in sys.argv[2:], "--refresh-quota" in sys.argv[2:])
    if action == "create-project" and len(sys.argv) >= 3:
        return cmd_create_project(sys.argv[2])
    if action == "stage-inbox" and len(sys.argv) >= 3:
        return cmd_stage_inbox(sys.argv[2:])
    if action == "stop-comfy":
        return cmd_stop_comfy()
    if action == "hibernate":
        return cmd_hibernate()
    if action == "check-updates":
        return cmd_check_updates()
    if action == "upgrade-desktop":
        return cmd_upgrade_desktop("--close-running" in sys.argv[2:])
    if action == "upgrade-cli":
        return cmd_upgrade_cli("--close-running" in sys.argv[2:])
    print(json.dumps({"ok": False, "error": f"Unknown action: {action}"}))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
