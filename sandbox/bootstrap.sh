#!/usr/bin/env bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
export LANG=C.UTF-8
install -d -m 0755 /etc/arizona-sandbox
printf 'BUILDING: network gate not yet accepted\n' >/etc/arizona-sandbox/NOT_READY
cat >/etc/wsl.conf <<'EOF'
[boot]
systemd=true
[automount]
enabled=false
mountFsTab=false
[interop]
enabled=false
appendWindowsPath=false
[network]
hostname=az-workstation
generateResolvConf=true
[user]
default=dev
EOF
if ! id dev >/dev/null 2>&1; then useradd -m -s /bin/bash dev; fi
# No sudo-group membership: an ordinary sandbox process cannot remove the firewall.
if ! id tunnel >/dev/null 2>&1; then useradd -r -M -s /usr/sbin/nologin tunnel; fi
install -d -o dev -g dev -m 0700 /home/dev/workspace /home/dev/workspace/io
install -d -o dev -g dev -m 0700 /home/dev/workspace/io/inbox /home/dev/workspace/io/outbox
printf 'export LANG=en_US.UTF-8\nexport LANGUAGE=en_US:en\n' >/etc/profile.d/sandbox-locale.sh
ln -snf /usr/share/zoneinfo/America/Los_Angeles /etc/localtime
printf 'America/Los_Angeles\n' >/etc/timezone
apt-get update
apt-get install -y --no-install-recommends python3 python3-venv python3-pip curl ca-certificates \
  iproute2 iptables nftables tcpdump locales fonts-liberation fonts-dejavu-core \
  xdg-utils dbus-x11 unzip git jq fonts-noto-cjk fonts-noto-color-emoji \
  mesa-utils libegl-mesa0 libgl1-mesa-dri libglx-mesa0
locale-gen en_US.UTF-8
update-locale LANG=en_US.UTF-8 LANGUAGE=en_US:en
printf 'BOOTSTRAP_COMPLETE\n'
