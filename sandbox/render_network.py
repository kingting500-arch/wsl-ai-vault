#!/usr/bin/python3
import ipaddress
import json
import os
import pwd
import subprocess
from pathlib import Path

root = Path("/etc/arizona-sandbox")
routes = json.loads(subprocess.check_output(["ip", "-j", "-4", "route", "show", "table", "main", "default", "dev", "eth0"]))
host = str(ipaddress.IPv4Address(routes[0]["gateway"]))
uid = pwd.getpwnam("tunnel").pw_uid
auth = json.loads((root / "router-auth.json").read_text())
net = json.loads((root / "network.json").read_text()) if (root / "network.json").exists() else {}
router_ip = str(ipaddress.IPv4Address(net.get("router", "192.0.2.10")))
router_port = int(net.get("router_port", 17898))
config = {
    "log": {"level": "warn"},
    "dns": {"servers": [{"type": "https", "tag": "us-doh", "server": "1.1.1.1",
                         "server_port": 443, "path": "/dns-query", "detour": "az-upstream"}],
            "final": "us-doh", "strategy": "ipv4_only"},
    "inbounds": [{"type": "tun", "tag": "tun-in", "interface_name": "tun0",
                  "address": ["10.255.0.1/30"], "mtu": 1400, "auto_route": True,
                  "strict_route": True, "stack": "system", "exclude_uid": [uid],
                  "route_exclude_address": [host + "/32", router_ip + "/32"]}],
    "outbounds": [{"type": "socks", "tag": "az-upstream", "server": router_ip,
                   "server_port": router_port, "version": "5", "network": "tcp",
                   "username": auth["username"], "password": auth["password"],
                   "bind_interface": "eth0"}],
    "route": {"rules": [{"port": 53, "action": "hijack-dns"},
                         {"network": "udp", "action": "reject"},
                         {"ip_is_private": True, "action": "reject"}],
              "final": "az-upstream", "auto_detect_interface": True},
}
os.umask(0o027)
(root / "sing-box.json").write_text(json.dumps(config, indent=2))
os.chown(root / "sing-box.json", 0, pwd.getpwnam("tunnel").pw_gid)
Path("/run/sandbox").mkdir(exist_ok=True)
os.chmod("/run/sandbox", 0o755)
(Path("/run/sandbox") / "host-gateway").write_text(host)
bridge = {"gateway": f"http://{host}:18100", "token_file": "/home/dev/.config/arizona-sandbox/bridge.token"}
(root / "bridge.json").write_text(json.dumps(bridge))
os.chmod(root / "bridge.json", 0o644)
rules = f'''table inet sandbox {{
 chain input {{
  type filter hook input priority -200; policy drop;
  meta nfproto ipv6 drop
  iifname "lo" accept
  iifname "tun0" accept
  ct state established,related accept
 }}
 chain forward {{ type filter hook forward priority -200; policy drop; }}
 chain output {{
  type filter hook output priority -200; policy drop;
  meta nfproto ipv6 drop
  oifname "lo" accept
  oifname "tun0" accept
  oifname "eth0" ip daddr {host} tcp dport 18100 accept
  oifname "eth0" meta skuid {uid} ip daddr {router_ip} tcp dport {router_port} accept
  reject with icmpx type admin-prohibited
 }}
}}
'''
existing = subprocess.run(["nft", "list", "table", "inet", "sandbox"], capture_output=True).returncode == 0
(root / "firewall.nft").write_text(("delete table inet sandbox\n" if existing else "") + rules)
