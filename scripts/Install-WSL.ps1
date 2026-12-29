#Requires -RunAsAdministrator
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$logRoot = Join-Path $root 'runtime\setup'
New-Item -ItemType Directory -Path $logRoot -Force | Out-Null
$stateFile = Join-Path $logRoot 'wsl-install-state.json'
$state = [ordered]@{status='starting'; startedAt=(Get-Date).ToString('o'); rebootRequested=$false}
function Save-State { $state | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $stateFile -Encoding UTF8 }
Save-State
try {
    $state.before = @(foreach ($feature in @('Microsoft-Windows-Subsystem-Linux','VirtualMachinePlatform')) {
        Get-WindowsOptionalFeature -Online -FeatureName $feature | Select-Object FeatureName,State
    })
    $state.status = 'installing'
    Save-State
    $process = Start-Process -FilePath "$env:WINDIR\System32\wsl.exe" -ArgumentList @('--install','--no-distribution','--web-download') -Wait -PassThru -WindowStyle Hidden -RedirectStandardOutput (Join-Path $logRoot 'wsl-install-stdout.log') -RedirectStandardError (Join-Path $logRoot 'wsl-install-stderr.log')
    $state.exitCode = $process.ExitCode
    $state.after = @(foreach ($feature in @('Microsoft-Windows-Subsystem-Linux','VirtualMachinePlatform')) {
        Get-WindowsOptionalFeature -Online -FeatureName $feature | Select-Object FeatureName,State
    })
    $state.rebootPending = (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending')
    $state.status = if ($process.ExitCode -in @(0,3010)) { 'installed_check_reboot' } else { 'failed' }
} catch {
    $state.status = 'failed'
    $state.error = $_.Exception.Message
} finally {
    $state.finishedAt = (Get-Date).ToString('o')
    Save-State
}
