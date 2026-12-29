"""Connect to the sidecar router over SSH with pinned host keys; never echo credentials."""
import json
import os
from pathlib import Path

import paramiko

SSH_DIR = Path(os.environ.get("SANDBOX_ROUTER_SSH_DIR", str(Path.home() / ".config/wsl-ai-vault/router")))
ROUTER_HOST = os.environ.get("SANDBOX_ROUTER_HOST", "192.0.2.10")
ROUTER_USER = os.environ.get("SANDBOX_ROUTER_USER", "router-admin")


def password():
    env_pw = os.environ.get("SANDBOX_ROUTER_PASSWORD")
    if env_pw:
        return env_pw
    import win32crypt
    return win32crypt.CryptUnprotectData(
        (SSH_DIR / "credential.dpapi.bin").read_bytes(), None, None, None, 0
    )[1].decode()


def connect():
    keys = paramiko.HostKeys(str(SSH_DIR / "known_hosts"))
    fingerprints = {key.asbytes() for host in keys.values() for key in host.values()}

    class VerifyPinnedAlias(paramiko.MissingHostKeyPolicy):
        def missing_host_key(self, client, hostname, key):
            if key.asbytes() not in fingerprints:
                raise RuntimeError("Router host key does not match the pinned key")

    client = paramiko.SSHClient()
    client.load_host_keys(str(SSH_DIR / "known_hosts"))
    client.set_missing_host_key_policy(VerifyPinnedAlias())
    client.connect(
        ROUTER_HOST,
        username=ROUTER_USER,
        password=password(),
        allow_agent=False,
        look_for_keys=False,
        timeout=10,
    )
    return client


def run_python(client, source, timeout=30):
    _, stdout, _ = client.exec_command("sudo -n true", timeout=8)
    cached = stdout.channel.recv_exit_status() == 0
    stdin, stdout, stderr = client.exec_command(
        "sudo -n python3 -" if cached else "sudo -S -p '' python3 -", timeout=timeout
    )
    if not cached:
        stdin.write(password() + "\n")
    stdin.write(source)
    stdin.flush()
    stdin.channel.shutdown_write()
    result = stdout.read().decode()
    if stdout.channel.recv_exit_status():
        raise RuntimeError("Router operation failed; no remote error details disclosed")
    return json.loads(result)
