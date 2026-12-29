#Requires -RunAsAdministrator
[CmdletBinding()]
param([Parameter(Mandatory)][string]$WslAddress, [Parameter(Mandatory)][string]$HostGateway)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$net = Get-Content -LiteralPath (Join-Path $root 'config\network.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$routerIp = $net.router
$routerPort = [int]$net.router_port
$vm = '{40E0AC32-46A5-438A-A0B2-2B479E8F2E90}'
$statePath = Join-Path $root 'runtime\setup\hyperv-before.xml'
if (-not (Test-Path -LiteralPath $statePath)) {
    Get-NetFirewallHyperVVMSetting -Name $vm | Export-Clixml -LiteralPath $statePath
}
# Narrow rules are established before switching the WSL VM's default outbound policy.
foreach ($name in @('Sandbox-Router-SOCKS','Sandbox-Host-Gateway')) {
    if (Get-NetFirewallHyperVRule -Name $name -ErrorAction SilentlyContinue) { throw "Rule already exists: $name" }
}
New-NetFirewallHyperVRule -Name 'Sandbox-Router-SOCKS' -DisplayName 'Arizona Sandbox router SOCKS' -Direction Outbound -VMCreatorId $vm -Protocol TCP -RemoteAddresses $routerIp -RemotePorts $routerPort -Action Allow | Out-Null
New-NetFirewallHyperVRule -Name 'Sandbox-Host-Gateway' -DisplayName 'Arizona Sandbox host GPU gateway' -Direction Outbound -VMCreatorId $vm -Protocol TCP -RemoteAddresses $HostGateway -RemotePorts 18100 -Action Allow | Out-Null
$gatewayProgram = & (Join-Path $root '.host-venv\Scripts\python.exe') -c 'import sys; print(sys._base_executable)'
New-NetFirewallRule -Name 'Sandbox-WSL-GPU-Inbound' -DisplayName 'Arizona Sandbox GPU from WSL only' -Direction Inbound -Action Allow -Protocol TCP -LocalAddress $HostGateway -LocalPort 18100 -RemoteAddress $WslAddress -Program $gatewayProgram.Trim() | Out-Null
Set-NetFirewallHyperVVMSetting -Name $vm -DefaultOutboundAction Block
Get-NetFirewallHyperVVMSetting -Name $vm | Select-Object Name,Enabled,DefaultInboundAction,DefaultOutboundAction | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $root 'runtime\setup\hyperv-applied.json') -Encoding UTF8
