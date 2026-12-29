import json
import subprocess
from pathlib import Path

root = Path(__file__).resolve().parents[1]
result = subprocess.run(['wsl','-d','claude-az','-u','dev','--exec','python3','-'],
    input=(root/'sandbox/test_preflight.py').read_bytes(),capture_output=True,timeout=15)
report=json.loads(result.stdout)
report['exit']=result.returncode
(root/'validation/preflight-tests.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report))
raise SystemExit(result.returncode)
