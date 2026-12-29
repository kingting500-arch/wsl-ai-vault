"""Detach all inherited stdio handles when spawning the host gateway."""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / 'runtime'
RUNTIME.mkdir(parents=True, exist_ok=True)

command = [
    'powershell.exe',
    '-NoProfile',
    '-ExecutionPolicy',
    'Bypass',
    '-File',
    str(ROOT / 'scripts' / 'Start-Gateway.ps1'),
]
base_flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
breakaway_flags = base_flags | getattr(subprocess, 'CREATE_BREAKAWAY_FROM_JOB', 0)

with (RUNTIME / 'gateway.stdout.log').open('wb') as out, (RUNTIME / 'gateway.stderr.log').open('wb') as err:
    try:
        process = subprocess.Popen(
            command,
            cwd=str(ROOT),
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=err,
            close_fds=True,
            creationflags=breakaway_flags,
        )
    except PermissionError:
        process = subprocess.Popen(
            command,
            cwd=str(ROOT),
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=err,
            close_fds=True,
            creationflags=base_flags,
        )

(RUNTIME / 'gateway.pid').write_text(f'{process.pid}\n', encoding='ascii')
print(process.pid)
