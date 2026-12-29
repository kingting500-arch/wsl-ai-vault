import json
import secrets
from pathlib import Path
from router_access import connect, run_python

ROOT = Path(__file__).resolve().parents[1]
auth_file = ROOT / "config/router-auth.local.json"
if not auth_file.exists():
    auth_file.write_text(json.dumps({"username": "sandbox", "password": secrets.token_hex(32)}), encoding="utf-8")
auth = json.loads(auth_file.read_text())
landing = json.loads((ROOT / "config/landing.local.json").read_text())
files = {path.name: path.read_text(encoding="utf-8") for path in (ROOT / "router").iterdir() if path.is_file()}
source = "AUTH=" + repr(auth) + "\nLANDING=" + repr(landing) + "\nFILES=" + repr(files) + "\n" + r'''
import json,copy,hashlib,subprocess,os
from pathlib import Path
import yaml
stage=Path('/var/lib/arizona-sandbox-staging')
stage.mkdir(mode=0o700,exist_ok=True)
main=Path(os.environ.get('SANDBOX_DAILY_ROUTER_CONFIG', '/etc/router-proxy/config.yaml'))
existing=yaml.safe_load(main.read_text())
relay=next(copy.deepcopy(p) for p in existing['proxies'] if os.environ.get('SANDBOX_RELAY_MATCH', 'US-Relay-01') in p['name'])
relay['name']='Relay-Primary'
relay_resolver={'hostname':relay['server'],'servers':existing['dns']['proxy-server-nameserver-policy'][relay['server']]}
(stage/'relay.json').write_text(json.dumps(relay_resolver))
os.chmod(stage/'relay.json',0o600)
residential=copy.deepcopy(LANDING)
residential.update(name='Egress-Primary',**{'dialer-proxy':'Relay-Primary'})
config={'mode':'rule','log-level':'warning','ipv6':False,'allow-lan':True,
        'listeners':[{'name':'sandbox-socks','type':'socks','listen':os.environ.get('SANDBOX_ROUTER_HOST', '192.0.2.10'),'port':17898,'udp':False,
                      'users':[AUTH],'proxy':'Egress-Primary'}],
        'proxies':[relay,residential],'rules':['MATCH,AZ-Mesa-Primary']}
if existing.get('interface-name'):
    config['interface-name']=existing['interface-name']
config_path=stage/'mihomo.yaml'
config_path.write_text(yaml.safe_dump(config,allow_unicode=True,sort_keys=False))
os.chmod(config_path,0o600)
for name,content in FILES.items():
    (stage/name).write_text(content)
checked=subprocess.run(['/usr/bin/verge-mihomo','-t','-d',str(stage),'-f',str(config_path)],capture_output=True,text=True)
(stage/'config-check.log').write_text(checked.stdout+checked.stderr)
if checked.returncode:raise RuntimeError('Mihomo candidate validation failed')
checked_shell=subprocess.run(['bash','-n',str(stage/'sandbox-router-firewall')],capture_output=True)
if checked_shell.returncode:raise RuntimeError('Firewall script syntax failed')
report={'ready_for_activation':True,'candidate_sha256':hashlib.sha256(config_path.read_bytes()).hexdigest(),
        'existing_main_config_sha256':hashlib.sha256(main.read_bytes()).hexdigest(),
        'dedicated_port':17898,'listener':os.environ.get('SANDBOX_ROUTER_HOST', '192.0.2.10'),'allowed_lan_client':os.environ.get('SANDBOX_ALLOWED_LAN_CLIENT', '192.0.2.20'),
        'upstream':'Relay-Primary -> '+LANDING['server']+':'+str(LANDING['port']),'existing_service_restart_required':False,
        'rollback':'stop and disable sandbox-egress/sandbox-ingress; remove only inet sandbox_ingress table',
        'config_test_passed':True}
(stage/'plan.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report))
'''
client = connect()
try:
    result = run_python(client, source, timeout=40)
finally:
    client.close()
(ROOT / "validation/router-staged-plan.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
print(json.dumps(result, indent=2))
