"""On-demand, loopback-only ComfyUI lifecycle; never interrupt another job."""
from __future__ import annotations

import errno
import json
import os
import socket
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .security import BridgeError


class ComfyService:
    def __init__(self, settings):
        self.settings = settings
        self.lock = threading.RLock()
        self._managed_pid: int | None = None
        self._idle_timer: threading.Timer | None = None
        self.has_active_jobs = lambda: False

    def has_managed_process(self) -> bool:
        with self.lock:
            return self._managed_pid is not None

    def cancel_idle_stop(self) -> None:
        with self.lock:
            timer = self._idle_timer
            self._idle_timer = None
        if timer is not None:
            timer.cancel()

    def schedule_idle_stop(self, delay_seconds: int | None = None) -> int:
        """Keep a gateway-managed ComfyUI warm across short gaps, then stop cleanly once truly idle."""
        delay = self.settings.comfy_idle_stop_seconds if delay_seconds is None else int(delay_seconds)
        with self.lock:
            if self._idle_timer is not None:
                self._idle_timer.cancel()
                self._idle_timer = None
            if delay <= 0 or self._managed_pid is None:
                return 0
            timer = threading.Timer(delay, self._idle_timer_fire)
            timer.daemon = True
            self._idle_timer = timer
            timer.start()
            return delay

    def _idle_timer_fire(self) -> None:
        with self.lock:
            self._idle_timer = None
            if self._managed_pid is None or self.has_active_jobs():
                return
        try:
            self.release_idle(unload_models=True, stop_managed_if_idle=True)
        except Exception:
            pass

    def stats(self, client):
        response = client.get(self.settings.comfy_url + "/system_stats")
        response.raise_for_status()
        value = response.json()
        if not isinstance(value.get("system"), dict) or not value["system"].get("comfyui_version"):
            raise BridgeError("comfyui_unverified_service", 409)
        return value["system"]

    def verify_directories(self, system):
        args = system.get("argv", [])
        if not isinstance(args, list) or not all(isinstance(x, str) for x in args):
            raise BridgeError("comfyui_unverified_service", 409)

        def option(name):
            if name in args:
                index = args.index(name) + 1
                if index < len(args):
                    return args[index]
            return next((x.split("=", 1)[1] for x in args if x.startswith(name + "=")), None)

        base = option("--base-directory")
        root = self.settings.comfy_root
        # The legacy launcher used main.py relative to its own venv. Check the
        # listener's executable/parent before interpreting that relative path.
        explicit = option("--input-directory") and option("--output-directory")
        if not base and not explicit:
            if not root or not self.legacy_listener_owned():
                raise BridgeError("comfyui_directory_mapping_unverified", 409)
            base = str(root)
        for flag, folder, expected in (
            ("--input-directory", "input", self.settings.comfy_input),
            ("--output-directory", "output", self.settings.comfy_output),
        ):
            value = option(flag) or str(Path(base) / folder)
            path = Path(value)
            if not path.is_absolute() or path.resolve() != expected.resolve():
                raise BridgeError("comfyui_directory_mapping_mismatch", 409)

    def legacy_listener_owned(self):
        if os.name != "nt" or not self.settings.comfy_python:
            return False
        port = urlsplit(self.settings.comfy_url).port or 80
        # Only numeric port is inserted; no command text comes from a request.
        script = ("$ErrorActionPreference='Stop'; $p=Get-NetTCPConnection -State Listen -LocalPort "
                  + str(port) + " | Select-Object -First 1; "
                  "$c=Get-CimInstance Win32_Process -Filter ('ProcessId='+$p.OwningProcess); "
                  "$a=Get-CimInstance Win32_Process -Filter ('ProcessId='+$c.ParentProcessId); "
                  "@($c.ExecutablePath,$a.ExecutablePath) | ConvertTo-Json -Compress")
        result = subprocess.run(["powershell.exe", "-NoProfile", "-Command", script],
                                capture_output=True, timeout=12, creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:
            return False
        paths = json.loads(result.stdout.decode("utf-8-sig"))
        return any(p and Path(p).resolve() == self.settings.comfy_python.resolve() for p in paths)

    def _is_port_bound(self, port: int) -> bool:
        """Authoritative kernel bind check: True if any process holds 127.0.0.1:port."""
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            probe.bind(("127.0.0.1", port))
            return False
        except OSError as exc:
            winerr = getattr(exc, "winerror", None)
            if winerr in (10048, 10013) or exc.errno in (errno.EADDRINUSE, errno.EACCES):
                return True
            return False
        finally:
            probe.close()

    def _probe_port_state(self, port: int) -> str:
        """Distinguish closed port from an open or backlog-stalled loopback listener.

        Note: Windows loopback TCP SYN retries take ~2.04s before raising
        ConnectionRefusedError (WinError 10061), so timeout must stay >= 5.0s
        to avoid mistaking a closed port for a stalled listener. In addition,
        when a Windows listener's accept backlog saturates during heavy GPU/VAE
        work, new SYNs can receive RST (ConnectionRefusedError) even though the
        socket is still bound; verify with an authoritative kernel bind check
        before reporting the port as closed.
        """
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=5.0):
                return "open"
        except TimeoutError:
            return "stalled"
        except OSError:
            return "stalled" if self._is_port_bound(port) else "closed"

    def ensure_online(self):
        self.cancel_idle_stop()
        timeout = httpx.Timeout(20.0, connect=5.0)
        host = urlsplit(self.settings.comfy_url)
        port = host.port or 80
        with self.lock, httpx.Client(trust_env=False, timeout=timeout, follow_redirects=False) as client:
            busy_deadline = time.monotonic() + min(self.settings.comfy_start_timeout, 120)
            while True:
                try:
                    self.verify_directories(self.stats(client))
                    return "reused"
                except (httpx.TimeoutException, httpx.ReadError, httpx.RemoteProtocolError):
                    # ComfyUI's single-threaded HTTP loop can stall briefly during heavy VAE decode
                    # or VRAM unload; wait for it to respond instead of spawning a duplicate instance.
                    if time.monotonic() >= busy_deadline:
                        break
                    time.sleep(2)
                except httpx.ConnectError:
                    # Only treat as offline if loopback port is genuinely closed; if stalled, keep waiting.
                    if self._probe_port_state(port) == "closed" or time.monotonic() >= busy_deadline:
                        break
                    time.sleep(2)
                except httpx.HTTPError:
                    break
            if self._probe_port_state(port) in {"open", "stalled"}:
                raise BridgeError("comfyui_port_occupied", 409)
            root, python = self.settings.comfy_root, self.settings.comfy_python
            if not root or not python or not python.is_file() or not (root / "main.py").is_file():
                raise BridgeError("comfyui_not_installed", 503)
            environment = {k: v for k, v in os.environ.items()
                           if "proxy" not in k.lower() and k not in {"PYTHONPATH", "PYTHONHOME"}}
            environment["PYTHONIOENCODING"] = "utf-8"
            cmd = [
                str(python), str(root / "main.py"), "--listen", "127.0.0.1", "--port", str(port),
                "--disable-auto-launch", "--input-directory", str(self.settings.comfy_input),
                "--output-directory", str(self.settings.comfy_output),
            ]
            if self.settings.comfy_reserve_vram_gb > 0:
                cmd += ["--reserve-vram", f"{self.settings.comfy_reserve_vram_gb:g}"]
            if self.settings.comfy_vram_headroom_gb > 0:
                cmd += ["--vram-headroom", f"{self.settings.comfy_vram_headroom_gb:g}"]
            with (self.settings.state_root / "comfy.stdout.log").open("ab") as out, (
                self.settings.state_root / "comfy.stderr.log").open("ab") as err:
                process = subprocess.Popen(
                    cmd,
                    cwd=root, env=environment, stdout=out, stderr=err,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            pid_file = self.settings.state_root / "comfy.pid"
            pid_file.write_text(str(process.pid))
            self._managed_pid = process.pid
            deadline = time.monotonic() + self.settings.comfy_start_timeout
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    self._managed_pid = None
                    try:
                        if pid_file.exists() and pid_file.read_text().strip() == str(process.pid):
                            pid_file.unlink()
                    except OSError:
                        pass
                    raise BridgeError("comfyui_start_failed", 503)
                try:
                    self.verify_directories(self.stats(client))
                    return "started"
                except httpx.HTTPError:
                    time.sleep(1)
            raise BridgeError("comfyui_start_timeout", 503)

    def _stop_managed_process(self) -> bool:
        """Cleanly terminate only a ComfyUI process tree spawned by this gateway."""
        with self.lock:
            timer = self._idle_timer
            self._idle_timer = None
            pid = self._managed_pid
            if pid is None:
                if timer is not None:
                    timer.cancel()
                return False
            self._managed_pid = None
        if timer is not None:
            timer.cancel()
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True,
                timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        else:
            try:
                os.kill(pid, 15)
            except ProcessLookupError:
                pass
        pid_file = self.settings.state_root / "comfy.pid"
        try:
            if pid_file.exists() and pid_file.read_text().strip() == str(pid):
                pid_file.unlink()
        except OSError:
            pass
        port = urlsplit(self.settings.comfy_url).port or 80
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            if self._probe_port_state(port) == "closed":
                break
            time.sleep(0.5)
        return True

    def recover_stalled_managed_job(self, prompt_id: str, client_id: str) -> bool:
        """Terminate a gateway-managed ComfyUI only if it is exclusively wedged on our timed-out job.

        Never touches an externally launched instance and never interrupts a foreign job.
        """
        with self.lock:
            if self._managed_pid is None:
                return False
            try:
                with httpx.Client(trust_env=False, timeout=httpx.Timeout(4.0, connect=2.0), follow_redirects=False) as client:
                    response = client.get(self.settings.comfy_url + "/queue")
                    if response.status_code == 200:
                        queue = response.json()
                        if not all(isinstance(queue.get(k), list) for k in ("queue_running", "queue_pending")):
                            return False
                        for bucket in ("queue_running", "queue_pending"):
                            for item in queue.get(bucket, []):
                                item_prompt = item[1] if isinstance(item, list) and len(item) >= 2 else None
                                item_client = (item[3].get("client_id")
                                               if isinstance(item, list) and len(item) >= 4 and isinstance(item[3], dict)
                                               else None)
                                if item_prompt != prompt_id and item_client != client_id:
                                    return False
            except httpx.HTTPError:
                # Managed ComfyUI HTTP loop itself is unresponsive; safe to reset our own wedged process.
                pass
            return self._stop_managed_process()

    def release_idle(self, unload_models: bool = True, stop_managed_if_idle: bool = False):
        # This never starts ComfyUI, interrupts a running job, or kills an externally started instance.
        self.cancel_idle_stop()
        timeout = httpx.Timeout(30.0, connect=5.0)
        port = urlsplit(self.settings.comfy_url).port or 80
        with self.lock, httpx.Client(trust_env=False, timeout=timeout, follow_redirects=False) as client:
            for attempt in range(2):
                try:
                    self.verify_directories(self.stats(client))
                    response = client.get(self.settings.comfy_url + "/queue")
                    response.raise_for_status()
                    queue = response.json()
                    if not all(isinstance(queue.get(k), list) for k in ("queue_running", "queue_pending")):
                        raise BridgeError("comfyui_unverified_queue", 502)
                    if queue["queue_running"] or queue["queue_pending"]:
                        return {"status": "busy", "release_requested": False}
                    response = client.post(
                        self.settings.comfy_url + "/free",
                        json={"unload_models": bool(unload_models), "free_memory": True},
                    )
                    response.raise_for_status()
                    if stop_managed_if_idle and self._managed_pid is not None:
                        recheck = client.get(self.settings.comfy_url + "/queue")
                        recheck.raise_for_status()
                        rq = recheck.json()
                        if not (rq.get("queue_running") or rq.get("queue_pending")):
                            stopped = self._stop_managed_process()
                            return {
                                "status": "stopped_idle" if stopped else "requested",
                                "release_requested": True,
                                "unload_models": bool(unload_models),
                                "process_stopped": bool(stopped),
                            }
                    return {
                        "status": "requested",
                        "release_requested": True,
                        "unload_models": bool(unload_models),
                    }
                except httpx.ConnectError:
                    if self._is_port_bound(port):
                        if attempt == 0:
                            time.sleep(1.5)
                            continue
                        raise BridgeError("comfyui_release_unavailable", 503) from None
                    return {"status": "offline", "release_requested": False}
                except (httpx.TimeoutException, httpx.ReadError, httpx.RemoteProtocolError):
                    if attempt == 0:
                        time.sleep(1.5)
                        continue
                    raise BridgeError("comfyui_release_unavailable", 503) from None
                except httpx.HTTPError:
                    raise BridgeError("comfyui_release_unavailable", 503) from None
