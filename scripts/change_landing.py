"""Apply the user's explicitly requested replacement to the dedicated service only."""
import json
from pathlib import Path
from router_access import connect, run_python

ROOT = Path(__file__).resolve().parents[1]
plan = json.loads((ROOT / "validation/router-staged-plan.json").read_text())
source = "EXPECTED=" + repr(plan["candidate_sha256"]) + "\n" + r'''
import hashlib,json,shutil,subprocess,os,yaml
from pathlib import Path
source=Path('/var/lib/arizona-sandbox-staging/mihomo.yaml')
target=Path('/etc/arizona-sandbox/mihomo.yaml')
if hashlib.sha256(source.read_bytes()).hexdigest()!=EXPECTED:raise RuntimeError('Candidate changed')
subprocess.run(['systemctl','stop','sandbox-egress.service'],check=True)
shutil.copy2(target,target.with_suffix('.previous.yaml'))
shutil.copy2(source,target)
os.chmod(target,0o600)
shutil.copy2(source.parent/'relay.json',target.parent/'relay.json')
os.chmod(target.parent/'relay.json',0o600)
Path('/usr/local/lib/arizona-sandbox').mkdir(exist_ok=True)
shutil.copy2(source.parent/'refresh-relay.py','/usr/local/lib/arizona-sandbox/refresh-relay.py')
os.chmod('/usr/local/lib/arizona-sandbox/refresh-relay.py',0o755)
shutil.copy2(source.parent/'sandbox-watchdog.py','/usr/local/lib/arizona-sandbox/sandbox-watchdog.py')
os.chmod('/usr/local/lib/arizona-sandbox/sandbox-watchdog.py',0o755)
shutil.copy2(source.parent/'sandbox-egress.service',Path('/etc/systemd/system/sandbox-egress.service'))
os.chmod('/etc/systemd/system/sandbox-egress.service',0o644)
watchdog_state = Path('/var/lib/sandbox-watchdog/status.json')
if watchdog_state.exists():
    watchdog_state.unlink()
subprocess.run(['systemctl','daemon-reload'],check=True)
result=subprocess.run(['systemctl','start','sandbox-egress.service'],capture_output=True)
if result.returncode:
    subprocess.run(['systemctl','stop','sandbox-egress.service'])
    raise RuntimeError('Replacement failed; service left stopped without old-IP fallback')
proxy = yaml.safe_load(target.read_text())['proxies'][1]
print(json.dumps({'activated':True,'landing':f"{proxy['server']}:{proxy['port']}",'type':proxy['type'],'automatic_fallback':False}))
'''
client = connect()
try:
    result = run_python(client, source, timeout=30)
finally:
    client.close()
(ROOT / "validation/landing-activation.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
print(json.dumps(result))
