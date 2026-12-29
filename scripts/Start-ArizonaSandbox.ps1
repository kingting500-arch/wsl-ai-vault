[CmdletBinding()]
param([ValidateSet('Check','Browser','Claude','ClaudeApp','Desktop')][string]$Mode = 'Desktop')
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = "$root\.host-venv\Scripts\python.exe"
$mutex = New-Object System.Threading.Mutex($false, 'Local\ArizonaSandboxStartup')
if (-not $mutex.WaitOne(0)) { throw 'Arizona Sandbox startup or network verification is already running. Wait for it to finish.' }
try {
    & $python "$root\scripts\configure_wsl_gateway.py"
    if ($LASTEXITCODE) { throw 'Could not determine WSL addresses.' }
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$root\scripts\Sync-WSLNetworkGuard.ps1" -Check
    if ($LASTEXITCODE -eq 2) {
        Write-Output 'WSL addresses changed. Updating only the approved Sandbox firewall rules; Windows may display UAC.'
        $elevated = Start-Process powershell.exe -Verb RunAs -WindowStyle Hidden -Wait -PassThru -ArgumentList '-NoProfile -ExecutionPolicy Bypass -File "`"$root\scripts\Sync-WSLNetworkGuard.ps1`""'
        if ($elevated.ExitCode) { throw 'Firewall synchronization was not completed.' }
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$root\scripts\Sync-WSLNetworkGuard.ps1" -Check
    }
    if ($LASTEXITCODE) { throw 'Windows WSL guard did not pass verification.' }
    $settings = Get-Content -LiteralPath "$root\config\host.wsl.local.json" -Raw -Encoding UTF8 | ConvertFrom-Json
    $token = (Get-Content -LiteralPath "$root\config\bridge.token" -Raw).Trim()
    $headers = @{'X-Bridge-Token'=$token}
    $url = 'http://' + $settings.bind_host + ':18100/v1/health'
    $healthy = $false
    try { $healthy = (Invoke-RestMethod -Uri $url -Headers $headers -TimeoutSec 4).exchange_mode -eq 'wsl' } catch {}
    if (-not $healthy) {
        $owned = Get-CimInstance Win32_Process | Where-Object {
            $_.CommandLine -match 'uvicorn arizona_sandbox.gateway:create_app' -and
            $_.ExecutablePath -like "$root\*\python.exe"
        }
        if ($owned) {
            $busy = & $python -c 'import sqlite3,json; c=sqlite3.connect(r"runtime/jobs.sqlite3"); print(sum(json.loads(r[0])["status"] in ("queued","running") for r in c.execute("select payload from jobs")))'
            if ([int]$busy -gt 0) { throw 'Existing GPU work is active. Wait for it before restarting the gateway.' }
            foreach ($item in $owned) { Stop-Process -Id $item.ProcessId -ErrorAction SilentlyContinue }
            Start-Sleep -Milliseconds 300
        }
        $gatewayPid = (& $python "$root\scripts\start_gateway_detached.py").Trim()
        if ($LASTEXITCODE -or -not $gatewayPid) { throw 'Could not start the detached host gateway.' }
        for ($n=0; $n -lt 20; $n++) {
            Start-Sleep -Milliseconds 500
            try { $healthy = (Invoke-RestMethod -Uri $url -Headers $headers -TimeoutSec 4).exchange_mode -eq 'wsl' } catch {}
            if ($healthy) { break }
        }
        if (-not $healthy) { throw 'The host gateway did not become ready. Inspect runtime/gateway.stderr.log.' }
    }
    & wsl.exe -d claude-az -u dev --cd /home/dev/workspace --exec /usr/local/bin/sandbox-preflight --check
    if ($LASTEXITCODE) { throw 'Sandbox startup gate failed; no app was launched.' }
    Write-Output 'Arizona Sandbox is ready. ComfyUI starts on demand for GPU jobs.'
} finally {
    $mutex.ReleaseMutex()
    $mutex.Dispose()
}
if ($Mode -in @('Browser','ClaudeApp','Desktop')) {
    & $python "$root\scripts\launch_sandbox_browser.py" $Mode
    if ($LASTEXITCODE) { throw "Sandbox $Mode launch failed; inspect runtime logs." }
} elseif ($Mode -eq 'Claude') {
    # This interactive CLI window is intentionally visible to its user.
    & wsl.exe -d claude-az -u dev --cd /home/dev/workspace --exec /usr/local/bin/claude
    exit $LASTEXITCODE
}
