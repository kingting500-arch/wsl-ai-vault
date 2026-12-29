"""Repair only the sandbox user's profile parents and its desktop display label."""
import json
import subprocess
from pathlib import Path

root = Path(__file__).resolve().parents[1]
script = r'''
set -euo pipefail
install -d -o dev -g dev -m 700 /home/dev/.config /home/dev/.cache
sed -i 's/Name=Arizona Sandbox Browser/Name=Arizona Sandbox Browser/' /usr/local/share/applications/google-chrome.desktop
runuser -u dev -- test -w /home/dev/.config
runuser -u dev -- test -w /home/dev/.cache
printf 'Chrome profile parents are writable by dev.\n'
'''
result = subprocess.run(['wsl','-d','claude-az','-u','root','--exec','bash','-s'], input=script.encode(),capture_output=True)
report={'exit':result.returncode,'stdout':result.stdout.decode(),'stderr':result.stderr.decode(),
        'cause':'The dev profile .config parent was owned by root; Chrome could not create its user-data directory.'}
(root/'validation/browser-profile-fix.json').write_text(json.dumps(report,indent=2))
readme=root/'README.md'
readme.write_text(readme.read_text(encoding='utf-8').replace('Arizona Sandbox','Arizona Sandbox').replace('Start-ArizonaSandbox.ps1','Start-ArizonaSandbox.ps1'),encoding='utf-8')
print(json.dumps(report))
raise SystemExit(result.returncode)
