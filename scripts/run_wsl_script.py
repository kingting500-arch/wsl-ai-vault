"""Send an LF-only script over stdin; no Windows drive mount is needed."""
import subprocess
import sys
from pathlib import Path

script = Path(sys.argv[1]).read_bytes().replace(b"\r\n", b"\n")
log = Path(sys.argv[2])
with log.open("wb") as output:
    result = subprocess.run(["wsl.exe", "-d", "claude-az", "-u", "root", "--cd", "/",
                             "--exec", "/usr/bin/env", "-i", "HOME=/root",
                             "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
                             "/bin/bash", "-s"], input=script, stdout=output, stderr=subprocess.STDOUT)
print("WSL script exit code:", result.returncode)
sys.exit(result.returncode)
