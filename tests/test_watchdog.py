import copy
import importlib.util
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('watchdog',ROOT/'router/sandbox-watchdog.py')
watchdog=importlib.util.module_from_spec(spec)
with patch.dict('sys.modules',{'fcntl':types.SimpleNamespace()}):
    spec.loader.exec_module(watchdog)


class RelayPolicy(unittest.TestCase):
    def setUp(self):
        self.base={'proxies':[{'name':'Relay-Primary','type':'trojan','server':'old.example','port':1},
                             {'server':'203.0.113.10','port':1080,'dialer-proxy':'Relay-Primary','password':'fixture'}],
                   'rules':['MATCH,AZ-Mesa-Primary'],'listeners':[{'port':17898}]}
        self.daily={'proxies':[{'name':'US-Relay-01','type':'trojan','server':'new.example','port':2}],
                    'dns':{'proxy-server-nameserver-policy':{'new.example':['https://resolver.example/dns-query']}}}

    def test_only_relay_changes_and_residential_credentials_unchanged(self):
        before=copy.deepcopy(self.base)
        result,resolver=watchdog.candidate(self.base,self.daily)
        self.assertEqual(self.base,before)
        self.assertEqual(result['proxies'][1],before['proxies'][1])
        self.assertEqual(result['listeners'],before['listeners'])
        self.assertEqual(result['rules'],before['rules'])
        self.assertEqual(result['proxies'][0]['port'],2)
        self.assertEqual(resolver['hostname'],'new.example')

    def test_wrong_residential_or_ambiguous_relay_rejected(self):
        self.base['proxies'][1]['server']='8.8.8.8'
        with self.assertRaises(ValueError):watchdog.candidate(self.base,self.daily)
        self.setUp()
        self.daily['proxies']*=2
        with self.assertRaises(ValueError):watchdog.candidate(self.base,self.daily)

    def test_unexpected_chain_or_non_https_resolver_rejected(self):
        self.daily['proxies'][0]['dialer-proxy']='DIRECT'
        with self.assertRaises(ValueError):watchdog.candidate(self.base,self.daily)
        self.setUp()
        self.daily['dns']['proxy-server-nameserver-policy']['new.example']=['http://resolver.example']
        with self.assertRaises(ValueError):watchdog.candidate(self.base,self.daily)

    def test_healthy_never_restarts(self):
        self.assertEqual(watchdog.decision({'failures':99},'matched',10000),'healthy')

    def test_two_failed_rounds_required(self):
        self.assertEqual(watchdog.decision({},'unavailable',10000),'wait')
        self.assertEqual(watchdog.decision({'failures':1},'unavailable',10000),'refresh')

    def test_cooldown_and_quarantine(self):
        self.assertEqual(watchdog.decision({'last_restart':9990,'failures':5},'unavailable',10000),'cooldown')
        self.assertEqual(watchdog.decision({'quarantined':True},'unavailable',10000),'quarantined')
        self.assertEqual(watchdog.decision({},'mismatch',10000),'quarantine')

    def test_probe_after_restart_settles_without_spurious_rollback(self):
        seq = iter(['unavailable', 'matched'])
        with patch.object(watchdog, 'probe', side_effect=lambda _: next(seq)), \
             patch.object(watchdog.time, 'sleep') as slp:
            self.assertEqual(watchdog.probe_after_restart({}, attempts=4, delay=1.5), 'matched')
            self.assertEqual(slp.call_count, 2)
        with patch.object(watchdog, 'probe', return_value='mismatch'), \
             patch.object(watchdog.time, 'sleep') as slp:
            self.assertEqual(watchdog.probe_after_restart({}, attempts=4, delay=1.5), 'mismatch')
            self.assertEqual(slp.call_count, 1)


if __name__=='__main__':unittest.main()
