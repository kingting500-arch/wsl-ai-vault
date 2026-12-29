#Requires -RunAsAdministrator
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$gatewayProgram = & (Join-Path $root '.host-venv\Scripts\python.exe') -c 'import sys; print(sys._base_executable)'
Set-NetFirewallRule -Name 'Sandbox-WSL-GPU-Inbound' -Program $gatewayProgram.Trim() -InterfaceAlias 'vEthernet (WSL (Hyper-V firewall))'
Get-NetFirewallRule -Name 'Sandbox-WSL-GPU-Inbound' | Get-NetFirewallApplicationFilter | Select-Object Program | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $root 'runtime\setup\gateway-firewall-fixed.json') -Encoding UTF8
