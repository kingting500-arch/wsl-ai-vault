import json
import subprocess
import sys

result = subprocess.run(["wsl.exe", *sys.argv[1:]], capture_output=True)

def decode(data):
    return data.decode("utf-16-le" if b"\x00" in data[:120] else "utf-8", errors="replace").lstrip("\ufeff")

print(json.dumps({"exit_code": result.returncode, "stdout": decode(result.stdout),
                  "stderr": decode(result.stderr)}, ensure_ascii=True))
sys.exit(result.returncode)
