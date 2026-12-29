"""Activate only the reviewed candidate; call after network-change confirmation."""
import json
from pathlib import Path
from router_access import connect, run_python

ROOT = Path(__file__).resolve().parents[1]
plan = json.loads((ROOT / "validation/router-staged-plan.json").read_text())
source = "EXPECTED=" + repr(plan["candidate_sha256"]) + "\n" + r'''
import hashlib,json,os,subprocess,shutil
from pathlib import Path
stage=Path('/var/lib/arizona-sandbox-staging')
if hashlib.sha256((stage/'mihomo.yaml').read_bytes()).hexdigest()!=EXPECTED:raise RuntimeError('Candidate changed')
dest=Path('/etc/arizona-sandbox')
if dest.exists():raise RuntimeError('Deployment already exists; review it before replacement')
if subprocess.run(['nft','list','table','inet','sandbox_ingress'],capture_output=True).returncode==0:raise RuntimeError('Firewall table already exists')
dest.mkdir(mode=0o700)
try:
    shutil.copy2(stage/'mihomo.yaml',dest/'mihomo.yaml')
    shutil.copy2(stage/'relay.json',dest/'relay.json')
    os.chmod(dest/'relay.json',0o600)
    helper=Path('/usr/local/lib/arizona-sandbox')
    helper.mkdir(exist_ok=True)
    shutil.copy2(stage/'refresh-relay.py',helper/'refresh-relay.py')
    os.chmod(helper/'refresh-relay.py',0o755)
    for name in ['sandbox-egress.service','sandbox-ingress.service']:
        target=Path('/etc/systemd/system')/name
        if target.exists():raise RuntimeError('Service unit already exists')
        shutil.copy2(stage/name,target)
        os.chmod(target,0o644)
    script=Path('/usr/local/sbin/sandbox-router-firewall')
    if script.exists():raise RuntimeError('Firewall helper already exists')
    shutil.copy2(stage/script.name,script)
    os.chmod(script,0o755)
    subprocess.run(['systemctl','daemon-reload'],check=True)
    subprocess.run(['systemctl','enable','--now','sandbox-ingress.service','sandbox-egress.service'],check=True,capture_output=True)
    active=subprocess.run(['systemctl','is-active','sandbox-egress.service'],capture_output=True,text=True)
    if active.returncode:raise RuntimeError('Dedicated service failed')
    print(json.dumps({'activated':True,'service':active.stdout.strip(),'main_config_unchanged':hashlib.sha256(Path('/etc/router-proxy/config.yaml').read_bytes()).hexdigest()==json.loads((stage/'plan.json').read_text())['existing_main_config_sha256']}))
except Exception:
    subprocess.run(['systemctl','disable','--now','sandbox-egress.service','sandbox-ingress.service'],capture_output=True)
    subprocess.run(['nft','delete','table','inet','sandbox_ingress'],capture_output=True)
    raise
'''
client = connect()
try:
    result = run_python(client, source, timeout=60)
finally:
    client.close()
(ROOT / "validation/router-activation.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
print(json.dumps(result, indent=2))
