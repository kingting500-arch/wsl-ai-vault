"""Deploy the verified Chrome graphics selection, preserving other runtime files."""
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

root = Path(__file__).resolve().parents[1]
backup = root / 'runtime/setup/webgl-repair-20261117'
backup.mkdir(parents=True, exist_ok=True)
base = ['wsl', '-d', 'claude-az', '-u', 'root', '--exec']
old = subprocess.run(base + ['cat', '/usr/local/bin/sandbox-preflight'], capture_output=True, check=True).stdout
before = backup / 'preflight.before.py'
if not before.exists():
    before.write_bytes(old)
source = (root / 'sandbox/preflight.py').read_bytes().replace(b'\r\n', b'\n')
compile(source, 'sandbox-preflight', 'exec')
writer = 'from pathlib import Path; import sys; p=Path("/usr/local/bin/sandbox-preflight"); p.write_bytes(sys.stdin.buffer.read()); p.chmod(0o755)'
subprocess.run(base + ['python3', '-c', writer], input=source, check=True)
installed = subprocess.run(base + ['cat', '/usr/local/bin/sandbox-preflight'], capture_output=True, check=True).stdout
if installed != source:
    raise RuntimeError('Installed preflight differs from source')
report = {
    'checked_at': datetime.now(timezone.utc).isoformat(),
    'backup': str(before),
    'scope': 'Environment of Chrome launched by sandbox-preflight only',
    'environment': {'GALLIUM_DRIVER': 'd3d12', 'MESA_D3D12_DEFAULT_ADAPTER_NAME': 'NVIDIA'},
    'source_matches_runtime': True,
    'requires_browser_relaunch': True,
}
(root / 'validation/chrome-graphics-deployment.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
print(json.dumps(report))
