import subprocess

source=r'''
import json
from pathlib import Path
path=Path('/etc/opt/chrome/policies/managed/sandbox.json')
policy=json.loads(path.read_text())
policy.pop('WebRtcIPHandlingPolicy',None)
policy['WebRtcIPHandling']='disable_non_proxied_udp'
path.write_text(json.dumps(policy,indent=2))
path.chmod(0o644)
print('Chrome WebRTC policy key corrected; the policy supports dynamic refresh.')
'''
subprocess.run(['wsl','-d','claude-az','-u','root','--exec','python3','-'],input=source.encode(),check=True)
