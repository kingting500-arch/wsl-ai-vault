"""Stage a localhost-only probe in WSL without mounting Windows drives."""
import io
import subprocess
import tarfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
buffer = io.BytesIO()
with tarfile.open(fileobj=buffer, mode='w') as archive:
    for name in ('webgl-check.html', 'webgl-check-server.py'):
        content = (root / 'sandbox' / name).read_bytes().replace(b'\r\n', b'\n')
        info = tarfile.TarInfo(name)
        info.size, info.mode = len(content), 0o644
        archive.addfile(info, io.BytesIO(content))
folder = '/home/dev/.cache/arizona-sandbox-webgl'
subprocess.run(['wsl', '-d', 'claude-az', '-u', 'dev', '--exec', 'mkdir', '-p', folder], check=True)
subprocess.run(['wsl', '-d', 'claude-az', '-u', 'dev', '--exec', 'tar', '-xf', '-', '-C', folder],
               input=buffer.getvalue(), check=True)
print('WebGL probe staged at ' + folder)
