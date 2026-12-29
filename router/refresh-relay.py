#!/usr/bin/python3
"""Resolve the relay using its provider DoH; keep business DNS inside the WSL tunnel."""
import base64
import concurrent.futures
import ipaddress
import json
import os
import socket
import statistics
import struct
import sys
import time
import urllib.request
from pathlib import Path
import yaml

config = yaml.safe_load(Path(sys.argv[1]).read_text())
resolver = json.loads(Path(sys.argv[2]).read_text())
relay = config["proxies"][0]
hostname = resolver["hostname"]
labels = b"".join(bytes([len(x)]) + x.encode("ascii") for x in hostname.split(".")) + b"\0"
query = struct.pack("!HHHHHH", 1778, 0x100, 1, 0, 0, 0) + labels + struct.pack("!HH", 1, 1)


def skip_name(data, offset):
    while data[offset]:
        if data[offset] & 0xC0 == 0xC0:
            return offset + 2
        offset += data[offset] + 1
    return offset + 1


def addresses(data):
    _, flags, questions, answers, _, _ = struct.unpack("!HHHHHH", data[:12])
    if flags & 0xF:
        return []
    offset = 12
    for _ in range(questions):
        offset = skip_name(data, offset) + 4
    ips = []
    for _ in range(answers):
        offset = skip_name(data, offset)
        kind, family, ttl, length = struct.unpack("!HHIH", data[offset:offset + 10])
        offset += 10
        if kind == 1 and family == 1 and length == 4:
            ip = ipaddress.IPv4Address(data[offset:offset + 4])
            if ip.is_global:
                ips.append(str(ip))
        offset += length
    return ips


def resolve(source):
    # Provider configuration is host-controlled, never supplied by a sandbox request.
    url = source.split("#", 1)[0] + "?dns=" + base64.urlsafe_b64encode(query).decode().rstrip("=")
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(urllib.request.Request(url, headers={"Accept": "application/dns-message"}), timeout=8) as response:
            return addresses(response.read(65536))
    except Exception:
        return []


with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    found = sorted({ip for result in pool.map(resolve, resolver["servers"][:8]) for ip in result})[:32]
if not found:
    raise SystemExit("Provider relay DNS unavailable; dedicated egress remains closed")


def probe(ip):
    durations = []
    for _ in range(3):
        start = time.monotonic()
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
                connection.settimeout(2)
                if config.get("interface-name"):
                    connection.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, config["interface-name"].encode() + b"\0")
                connection.connect((ip, int(relay["port"])))
            durations.append(time.monotonic() - start)
        except OSError:
            pass
    return (3 - len(durations), statistics.median(durations) if durations else float("inf"), ip)


with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    ranked = sorted(pool.map(probe, found))
if ranked[0][0] > 1:
    raise SystemExit("No responsive provider relay entrance; dedicated egress remains closed")
relay.setdefault("sni", hostname)
relay["server"] = ranked[0][2]
os.umask(0o077)
Path(sys.argv[3]).write_text(yaml.safe_dump(config, allow_unicode=True, sort_keys=False))
print("Provider relay entrances checked; runtime configuration generated with unchanged residential exit")
