[CmdletBinding()]
param([string]$Config = '')
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
if (-not $Config) { $Config = Join-Path $root 'config\host.wsl.local.json' }
$settings = Get-Content -LiteralPath $Config -Raw -Encoding UTF8 | ConvertFrom-Json
$env:SANDBOX_CONFIG = (Resolve-Path -LiteralPath $Config).Path
Set-Location -LiteralPath $root
& "$root\.host-venv\Scripts\python.exe" -m uvicorn arizona_sandbox.gateway:create_app --factory --host $settings.bind_host --port $settings.port --no-access-log --no-proxy-headers --workers 1 --log-level warning
exit $LASTEXITCODE
