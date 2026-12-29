[CmdletBinding()]
param([switch]$Check)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$net = Get-Content -LiteralPath (Join-Path $root 'config\network.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$routerIp = $net.router
$routerPort = [int]$net.router_port
$addresses = Get-Content -LiteralPath "$root\runtime\setup\wsl-addresses.json" -Raw | ConvertFrom-Json
$hostIp = ([System.Net.IPAddress]::Parse($addresses.host_gateway)).ToString()
$guestIp = ([System.Net.IPAddress]::Parse($addresses.wsl_address)).ToString()
$vm = '{40E0AC32-46A5-438A-A0B2-2B479E8F2E90}'
$program = (& "$root\.host-venv\Scripts\python.exe" -c 'import sys; print(sys._base_executable)').Trim()
$vmState = Get-NetFirewallHyperVVMSetting -Name $vm -PolicyStore ActiveStore
$router = Get-NetFirewallHyperVRule -Name 'Sandbox-Router-SOCKS' -ErrorAction SilentlyContinue
$hostRule = Get-NetFirewallHyperVRule -Name 'Sandbox-Host-Gateway' -ErrorAction SilentlyContinue
$inbound = Get-NetFirewallRule -Name 'Sandbox-WSL-GPU-Inbound' -ErrorAction SilentlyContinue
$filter = if ($inbound) { $inbound | Get-NetFirewallAddressFilter }
$appFilter = if ($inbound) { $inbound | Get-NetFirewallApplicationFilter }
$ifFilter = if ($inbound) { $inbound | Get-NetFirewallInterfaceFilter }
$interface = (Get-NetIPAddress -AddressFamily IPv4 -IPAddress $hostIp -ErrorAction SilentlyContinue | Select-Object -First 1).InterfaceAlias
$current = ($vmState.Enabled -eq 'True' -and $vmState.DefaultOutboundAction -eq 'Block' -and
    $router -and $router.Action -eq 'Allow' -and $router.RemoteAddresses -contains $routerIp -and
    $hostRule -and $hostRule.RemoteAddresses -contains $hostIp -and $hostRule.RemotePorts -contains '18100' -and
    $inbound -and $inbound.Enabled -eq 'True' -and $filter.LocalAddress -contains $hostIp -and
    $filter.RemoteAddress -contains $guestIp -and $appFilter.Program -eq $program -and
    $interface -and $ifFilter.InterfaceAlias -contains $interface)
if ($Check) { if ($current) { exit 0 } else { exit 2 } }
if ($current) { exit 0 }
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
if (-not ([Security.Principal.WindowsPrincipal]$identity).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Updating the approved WSL firewall scope requires elevation.'
}
if (-not $router -or -not $hostRule -or -not $inbound) {
    throw 'Initial guard rules are missing. Use the reviewed initial installation, not automatic recreation.'
}
Set-NetFirewallHyperVRule -Name 'Sandbox-Router-SOCKS' -Direction Outbound -Protocol TCP -RemoteAddresses $routerIp -RemotePorts $routerPort -Action Allow
Set-NetFirewallHyperVRule -Name 'Sandbox-Host-Gateway' -Direction Outbound -Protocol TCP -RemoteAddresses $hostIp -RemotePorts 18100 -Action Allow
$interface = (Get-NetIPAddress -AddressFamily IPv4 -IPAddress $hostIp).InterfaceAlias
Set-NetFirewallRule -Name 'Sandbox-WSL-GPU-Inbound' -Enabled True -Direction Inbound -Action Allow -Protocol TCP -LocalAddress $hostIp -LocalPort 18100 -RemoteAddress $guestIp -Program $program -InterfaceAlias $interface
Set-NetFirewallHyperVVMSetting -Name $vm -DefaultOutboundAction Block
Write-Output 'WSL address-specific firewall rules synchronized.'
