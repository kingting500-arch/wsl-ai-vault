"""Detach all inherited stdio handles so the GUI launcher can finish after a cold start.
Includes a lightweight self-heal guard for WSLg hung-RDP (msrdc) and orphaned headless claude-desktop locks."""
import ctypes
import ctypes.wintypes
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
mode = sys.argv[1]
if mode not in {'Browser', 'ClaudeApp', 'Desktop'}:
    raise SystemExit('Invalid launch mode')

CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def _wsl_out(cmd: list[str], timeout: int = 8) -> str:
    try:
        r = subprocess.run(
            ['wsl.exe', '-d', 'claude-az', '-u', 'dev', '--exec', *cmd],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
        return r.stdout if r.returncode == 0 else ''
    except Exception:
        return ''


def _has_msrdc_window(title_substr: str) -> bool:
    """Return True if a Windows WSLg (msrdc.exe) window matching title_substr currently exists."""
    try:
        ps = subprocess.run(
            ['powershell', '-NoProfile', '-Command',
             'Get-Process msrdc -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id'],
            capture_output=True, text=True, timeout=5, creationflags=CREATE_NO_WINDOW,
        )
        msrdc_pids = {int(x) for x in ps.stdout.split() if x.strip().isdigit()}
        if not msrdc_pids:
            return False
        user32 = ctypes.windll.user32
        found = False
        target = title_substr.lower()

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)
        def _cb(hwnd, _):
            nonlocal found
            if not user32.IsWindowVisible(hwnd):
                return True
            pid = ctypes.wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in msrdc_pids:
                buf = ctypes.create_unicode_buffer(256)
                user32.GetWindowTextW(hwnd, buf, 256)
                t = buf.value.lower()
                base_t = t.removesuffix('(claude-az)').strip()
                if target in base_t and 'chrome' not in base_t:
                    found = True
                    return False
            return True

        user32.EnumWindows(_cb, 0)
        return found
    except Exception:
        return True  # fail-safe: assume window exists so we never kill blindly


def _heal_wslg_rdp_if_broken() -> None:
    """If WSLg weston lost its Windows msrdc RDP peer, recycle msrdc.exe so WSLGd reconnects."""
    tail = _wsl_out(['tail', '-n', '25', '/mnt/wslg/wlog.log'])
    if not tail:
        return
    last_accept = tail.rfind('Accepted client:')
    last_bad = max(
        tail.rfind('Listening on socket'),
        tail.rfind('Broken pipe'),
        tail.rfind('Incorrect RDP header'),
    )
    if last_bad > last_accept:
        subprocess.run(
            ['powershell', '-NoProfile', '-Command',
             'Get-Process msrdc -ErrorAction SilentlyContinue | Stop-Process -Force'],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=5, creationflags=CREATE_NO_WINDOW,
        )
        for _ in range(10):
            time.sleep(0.5)
            t2 = _wsl_out(['tail', '-n', '15', '/mnt/wslg/wlog.log'])
            if t2.rfind('Accepted client:') > max(t2.rfind('Listening on socket'), t2.rfind('Broken pipe')):
                break


def _heal_orphaned_desktop_if_stuck() -> None:
    """If claude-desktop holds SingletonLock with no WSLg window on Windows and idle CLI children, reset it."""
    ps_out = _wsl_out(['ps', '-eo', 'pid,etimes,%cpu,args'])
    desktop_pids: list[tuple[int, int]] = []
    busy_cli = False
    for ln in ps_out.splitlines()[1:]:
        parts = ln.split(None, 3)
        if len(parts) < 4 or not parts[0].isdigit():
            continue
        pid, etimes, cpu, args = int(parts[0]), int(parts[1]), float(parts[2]), parts[3]
        if '/usr/lib/claude-desktop/claude-desktop' in args and '--type=' not in args:
            desktop_pids.append((pid, etimes))
        if '/.config/Claude/claude-code/' in args and cpu >= 3.0:
            busy_cli = True
    if not desktop_pids or busy_cli:
        return
    if any(et < 15 for _, et in desktop_pids):
        return
    if _has_msrdc_window('Claude'):
        return
    # Stale windowless claude-desktop detected: cleanly stop and WAIT until 0 processes & locks remain
    _wsl_out([
        'python3', '-c',
        'import os,signal,subprocess,time,glob\n'
        'def get_pids():\n'
        '  out=subprocess.check_output(["ps","-eo","pid,args"],text=True)\n'
        '  mains, allp = [], []\n'
        '  for l in out.splitlines()[1:]:\n'
        '    if "/usr/lib/claude-desktop/" in l or "/.config/Claude/claude-code/" in l:\n'
        '      p=int(l.split()[0])\n'
        '      allp.append(p)\n'
        '      if "/usr/lib/claude-desktop/claude-desktop" in l and "--type=" not in l:\n'
        '        mains.append(p)\n'
        '  return mains, allp\n'
        'mains, allp = get_pids()\n'
        'for p in (mains or allp):\n'
        '  try: os.kill(p, signal.SIGTERM)\n'
        '  except Exception: pass\n'
        'for _ in range(40):\n'
        '  time.sleep(0.25)\n'
        '  if not get_pids()[1]: break\n'
        '_, rem = get_pids()\n'
        'if rem:\n'
        '  for p in rem:\n'
        '    try: os.kill(p, signal.SIGKILL)\n'
        '    except Exception: pass\n'
        '  for _ in range(20):\n'
        '    time.sleep(0.25)\n'
        '    if not get_pids()[1]: break\n'
        'for f in glob.glob("/home/dev/.config/Claude/Singleton*"):\n'
        '  try: os.unlink(f)\n'
        '  except Exception: pass\n'
        'time.sleep(0.5)\n'
    ], timeout=22)


_heal_wslg_rdp_if_broken()
if mode == 'Desktop':
    _heal_orphaned_desktop_if_stuck()

if mode == 'Desktop':
    command = ['wsl.exe', '-d', 'claude-az', '-u', 'dev', '--cd', '/home/dev/workspace', '--exec',
               '/usr/local/bin/sandbox-preflight', '--desktop']
    log_stem = 'desktop'
else:
    target = '--app=https://claude.ai/' if mode == 'ClaudeApp' else 'https://claude.ai/'
    command = ['wsl.exe', '-d', 'claude-az', '-u', 'dev', '--cd', '/home/dev/workspace', '--exec',
               '/usr/local/bin/sandbox-preflight', '--chrome', '--no-first-run', target]
    log_stem = 'chrome'

with (ROOT / f'runtime/{log_stem}.stdout.log').open('wb') as output, (ROOT / f'runtime/{log_stem}.stderr.log').open('wb') as error:
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=output, stderr=error,
                               close_fds=True, creationflags=CREATE_NO_WINDOW)
    for _ in range(16):
        time.sleep(0.5)
        code = process.poll()
        if code is not None:
            if code:
                raise SystemExit(f'Sandbox {mode} launch failed; inspect runtime/{log_stem}.stderr.log')
            break
print(f'{mode} launch requested.')
