#!/bin/bash
set -euo pipefail
install -d -o dev -g dev -m 755 /home/dev/.local/share/applications
# User-level files survive Chrome and Claude Desktop package upgrades. All IDs route through the gate.
for id in arizona-sandbox-browser com.google.Chrome google-chrome; do
  install -o dev -g dev -m 644 /opt/arizona-sandbox/arizona-sandbox-browser.desktop "/home/dev/.local/share/applications/$id.desktop"
done

cat >/usr/local/bin/claude-desktop <<'EOF'
#!/usr/bin/env bash
exec /usr/local/bin/sandbox-preflight --desktop "$@"
EOF
chmod 755 /usr/local/bin/claude-desktop

cat >/home/dev/.local/share/applications/com.anthropic.Claude.desktop <<'EOF'
[Desktop Entry]
Name=Claude Desktop (Sandbox)
Comment=Official Claude Desktop inside Arizona Sandbox
GenericName=AI Assistant
Exec=/usr/local/bin/claude-desktop %U
Icon=claude-desktop
Type=Application
StartupNotify=true
StartupWMClass=com.anthropic.Claude
SingleMainWindow=true
Categories=Utility;Development;
MimeType=x-scheme-handler/claude;application/vnd.anthropic.mcpb;application/vnd.anthropic.skill;
EOF
chown dev:dev /home/dev/.local/share/applications/com.anthropic.Claude.desktop
chmod 644 /home/dev/.local/share/applications/com.anthropic.Claude.desktop

install -d -o dev -g dev -m 700 /home/dev/.config/Claude
if [[ ! -f /home/dev/.config/Claude/claude_desktop_config.json ]]; then
  cat >/home/dev/.config/Claude/claude_desktop_config.json <<'EOF'
{
  "mcpServers": {
    "local-gpu-bridge": {
      "command": "/usr/local/bin/local-gpu-bridge",
      "args": []
    }
  }
}
EOF
  chown dev:dev /home/dev/.config/Claude/claude_desktop_config.json
  chmod 600 /home/dev/.config/Claude/claude_desktop_config.json
fi

runuser -u dev -- env HOME=/home/dev xdg-mime default arizona-sandbox-browser.desktop x-scheme-handler/http
runuser -u dev -- env HOME=/home/dev xdg-mime default arizona-sandbox-browser.desktop x-scheme-handler/https
runuser -u dev -- env HOME=/home/dev xdg-mime default arizona-sandbox-browser.desktop text/html
runuser -u dev -- env HOME=/home/dev xdg-mime default arizona-sandbox-browser.desktop application/xhtml+xml
runuser -u dev -- env HOME=/home/dev xdg-mime default com.anthropic.Claude.desktop x-scheme-handler/claude
if command -v update-desktop-database >/dev/null; then
  runuser -u dev -- update-desktop-database /home/dev/.local/share/applications
fi
