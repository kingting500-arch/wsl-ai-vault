"""Verify installed launch routing without opening a browser or touching authentication."""
import json
import os
import runpy
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

gate=runpy.run_path('/usr/local/bin/sandbox-preflight')
main=gate['main']
scope=main.__globals__
checks={'all_checks':True}
observed=[]
class ExecCaptured(Exception):pass
def capture(path,args):
    observed.append({'binary':path,'args':args,'browser':os.environ.get('BROWSER'),
                     'driver':os.environ.get('GALLIUM_DRIVER'),'adapter':os.environ.get('MESA_D3D12_DEFAULT_ADAPTER_NAME')})
    raise ExecCaptured()
for kind in ['--chrome','--claude']:
    with patch.dict(scope,{'inspect':lambda: (checks,{'status':'matched'})}), patch.object(sys,'argv',['sandbox-preflight',kind,'https://example.invalid/']), patch.object(os,'execv',side_effect=capture), patch.dict(os.environ,{},clear=True):
        try:main()
        except ExecCaptured:pass
report={
 'chrome_uses_d3d12':observed[0]['driver']=='d3d12' and observed[0]['adapter']=='NVIDIA',
 'chrome_keeps_english':observed[0]['args'][1]=='--lang=en-US',
 'claude_browser_hook':observed[1]['browser']=='/usr/local/bin/sandbox-browser',
}
for scheme in ['http','https']:
    result=subprocess.run(['xdg-mime','query','default','x-scheme-handler/'+scheme],capture_output=True,text=True)
    report[scheme+'_default']=result.stdout.strip()=='arizona-sandbox-browser.desktop'
desktop=Path('/home/dev/.local/share/applications/arizona-sandbox-browser.desktop').read_text()
report['desktop_uses_gate']='Exec=/usr/local/bin/sandbox-browser %U' in desktop
for args,name in [(['-L'],'list'),(['--query-gpu=name,memory.total','--format=csv,noheader,nounits'],'csv'),(['--invalid-sandbox-test-flag'],'error')]:
    a=subprocess.run(['/usr/local/bin/nvidia-smi',*args],capture_output=True)
    b=subprocess.run(['/usr/lib/wsl/lib/nvidia-smi',*args],capture_output=True)
    report['nvidia_'+name+'_native_compatible']=(a.returncode==b.returncode and a.stdout==b.stdout and a.stderr==b.stderr)
print(json.dumps(report))
raise SystemExit(0 if all(report.values()) else 1)
