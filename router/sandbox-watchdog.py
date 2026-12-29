#!/usr/bin/python3
"""Refresh only the approved relay after repeated failure; fixed residential exit."""
import copy
import fcntl
import ipaddress
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
import yaml

CONFIG = Path('/etc/arizona-sandbox')
STATE = Path('/var/lib/sandbox-watchdog')
DAILY = Path(os.environ.get('SANDBOX_DAILY_ROUTER_CONFIG', '/etc/router-proxy/config.yaml'))
EXPECTED = os.environ.get('SANDBOX_EXPECTED_EGRESS', '203.0.113.10')
RELAY_MATCH = os.environ.get('SANDBOX_RELAY_MATCH', 'US-Relay-01')
ROUTER_PROXY = os.environ.get('SANDBOX_ROUTER_PROXY', 'socks5h://192.0.2.10:17898')


def candidate(current, daily):
    result = copy.deepcopy(current)
    residential = result['proxies'][1]
    if residential.get('server') != EXPECTED or residential.get('dialer-proxy') != 'Relay-Primary':
        raise ValueError('residential_configuration_changed')
    matches = [
        x for x in daily['proxies']
        if RELAY_MATCH in x.get('name', '')
        and x.get('type') == result['proxies'][0].get('type')
        and not x.get('dialer-proxy')
    ]
    if len(matches) != 1:
        raise ValueError('approved_relay_not_unique')
    relay = copy.deepcopy(matches[0])
    relay['name'] = 'Relay-Primary'
    if relay.get('dialer-proxy'):
        raise ValueError('unexpected_relay_chain')
    hostname = relay['server']
    resolvers = daily['dns']['proxy-server-nameserver-policy'][hostname]
    if isinstance(resolvers, str):
        resolvers = [resolvers]
    if not resolvers or not all(x.startswith('https://') for x in resolvers):
        raise ValueError('invalid_provider_resolver')
    result['proxies'][0] = relay
    return result, {'hostname': hostname, 'servers': resolvers}


def probe(config):
    listener = config['listeners'][0]
    auth = listener['users'][0]
    # Credentials go over stdin, never argv or journal output.
    for endpoint in ('https://api.ipify.org', 'https://ipv4.icanhazip.com'):
        lines = {'proxy': ROUTER_PROXY,
                 'proxy-user': auth['username'] + ':' + auth['password'], 'url': endpoint,
                 'noproxy': '', 'connect-timeout': '6', 'max-time': '12'}
        data = '\n'.join(k + ' = ' + json.dumps(v) for k, v in lines.items())
        try:
            run = subprocess.run(['curl', '--silent', '--fail', '--config', '-'], input=data,
                                 text=True, capture_output=True, timeout=15,
                                 env={k: v for k, v in os.environ.items() if 'proxy' not in k.lower()})
        except subprocess.TimeoutExpired:
            continue
        if run.returncode == 0:
            try:
                observed = str(ipaddress.IPv4Address(run.stdout.strip()))
            except ValueError:
                continue
            return 'matched' if observed == EXPECTED else 'mismatch'
    return 'unavailable'


def write(path, data):
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(data)
    temporary.chmod(0o600)
    temporary.replace(path)


def decision(state, status, now):
    if status == 'mismatch':
        return 'quarantine'
    if status == 'matched':
        return 'healthy'
    if state.get('quarantined'):
        return 'quarantined'
    if now - state.get('last_restart', 0) < 120:
        return 'cooldown'
    return 'refresh' if state.get('failures', 0) + 1 >= 2 else 'wait'


def probe_after_restart(config, attempts=4, delay=1.5):
    """Give verge-mihomo a short settle window to bind :17898 after restart."""
    last = 'unavailable'
    for _ in range(attempts):
        time.sleep(delay)
        last = probe(config)
        if last != 'unavailable':
            return last
    return last


def main():
    os.umask(0o077)
    STATE.mkdir(parents=True, exist_ok=True)
    with (STATE / 'lock').open('w') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        status_path = STATE / 'status.json'
        state = json.loads(status_path.read_text()) if status_path.exists() else {}
        current = yaml.safe_load((CONFIG / 'mihomo.yaml').read_text())
        status = probe(current)
        now = time.time()
        action = decision(state, status, now)
        state.update(checked_at=now, probe=status, action=action,
                     failures=0 if status == 'matched' else state.get('failures', 0) + 1)
        if action == 'quarantine':
            subprocess.run(['systemctl', 'stop', 'sandbox-egress.service'], check=True, capture_output=True)
            state['quarantined'] = True
        elif action == 'refresh':
            state['last_restart'] = now
            try:
                daily = yaml.safe_load(DAILY.read_text())
                config, resolver = candidate(current, daily)
                with tempfile.TemporaryDirectory(prefix='candidate-', dir=STATE) as folder:
                    folder = Path(folder)
                    config_data = yaml.safe_dump(config, allow_unicode=True, sort_keys=False)
                    relay_data = json.dumps(resolver)
                    write(folder / 'mihomo.yaml', config_data)
                    write(folder / 'relay.json', relay_data)
                    resolved = subprocess.run(['python3', '/usr/local/lib/arizona-sandbox/refresh-relay.py',
                                               str(folder / 'mihomo.yaml'), str(folder / 'relay.json'),
                                               str(folder / 'runtime.yaml')], capture_output=True, timeout=45)
                    if resolved.returncode:
                        raise ValueError('relay_resolution_failed')
                    checked = subprocess.run(['/usr/bin/verge-mihomo', '-t', '-d', str(folder),
                                              '-f', str(folder / 'runtime.yaml')], capture_output=True, timeout=20)
                    if checked.returncode:
                        raise ValueError('candidate_validation_failed')
                    old_config = (CONFIG / 'mihomo.yaml').read_text()
                    old_relay = (CONFIG / 'relay.json').read_text()
                    write(STATE / 'mihomo.before.yaml', old_config)
                    write(STATE / 'relay.before.json', old_relay)
                    try:
                        write(CONFIG / 'mihomo.yaml', config_data)
                        write(CONFIG / 'relay.json', relay_data)
                        subprocess.run(['systemctl', 'restart', 'sandbox-egress.service'],
                                       check=True, capture_output=True, timeout=60)
                        restored = probe_after_restart(config)
                        if restored != 'matched':
                            raise ValueError('refresh_probe_failed')
                        state.update(action='recovered', failures=0)
                    except Exception:
                        write(CONFIG / 'mihomo.yaml', old_config)
                        write(CONFIG / 'relay.json', old_relay)
                        subprocess.run(['systemctl', 'restart', 'sandbox-egress.service'],
                                       capture_output=True, timeout=60)
                        state['action'] = 'rolled_back'
            except Exception:
                # No credentials, hostnames, upstream errors or request data in logs.
                state['action'] = 'refresh_failed'
        write(status_path, json.dumps(state))
        print(json.dumps({'probe': status, 'action': state['action']}))


if __name__ == '__main__':
    main()
