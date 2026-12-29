"""Exercise checker failure/mismatch handling without changing live network policy."""
import json
import os
import runpy
import subprocess
from unittest.mock import patch

from pathlib import Path
_pf = Path('/usr/local/bin/sandbox-preflight')
gate = runpy.run_path(str(_pf if _pf.exists() else Path(__file__).with_name('preflight.py')))
report = {}
for name, replies, proxy, expected, count in [
    ('wrong_ip_blocks_without_fallback', [(0,'203.0.113.9'),(0,'203.0.113.10')], False, False, 1),
    ('checker_failure_uses_same_route_second_checker', [(28,''),(0,'203.0.113.10')], False, True, 2),
    ('both_checkers_fail_closed', [(6,''),(28,'')], False, False, 2),
    ('proxy_environment_skips_network', [], True, False, 0),
]:
    calls=[]
    def fake_run(args, **kwargs):
        if args[0]=='curl':
            code, body = replies[len(calls)]
            calls.append(args)
            return subprocess.CompletedProcess(args, code, stdout=body, stderr='')
        return subprocess.CompletedProcess(args, 0, stdout='', stderr='')
    with patch.dict(os.environ, {'HTTP_PROXY':'http://127.0.0.1:9'} if proxy else {}, clear=True):
        with patch.object(gate['subprocess'], 'run', side_effect=fake_run):
            checks, details = gate['inspect']()
    report[name] = checks['expected_egress'] == expected and len(calls) == count
print(json.dumps(report))
raise SystemExit(int(not all(report.values())))
