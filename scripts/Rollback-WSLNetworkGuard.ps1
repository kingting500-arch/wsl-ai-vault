#Requires -RunAsAdministrator
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$before = Import-Clixml -LiteralPath (Join-Path $root 'runtime\setup\hyperv-before.xml')
Set-NetFirewallHyperVVMSetting -Name $before.Name -DefaultOutboundAction $before.DefaultOutboundAction
foreach ($name in @('Sandbox-Router-SOCKS','Sandbox-Host-Gateway')) {
    Get-NetFirewallHyperVRule -Name $name -ErrorAction SilentlyContinue | Remove-NetFirewallHyperVRule
}
Get-NetFirewallRule -Name 'Sandbox-WSL-GPU-Inbound' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
wsl --terminate claude-az
