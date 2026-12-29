[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][ValidateSet('Check','ClaudeApp','Browser','Code','ReleaseGpu')][string]$Action,
    [Parameter(Mandatory=$true)][string]$StatePath,
    [Parameter(Mandatory=$true)][string]$LogPath
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$runtime = [IO.Path]::GetFullPath((Join-Path $root 'runtime\launcher')) + [IO.Path]::DirectorySeparatorChar
foreach ($path in @($StatePath,$LogPath)) {
    if (-not [IO.Path]::GetFullPath($path).StartsWith($runtime,[StringComparison]::OrdinalIgnoreCase)) {
        throw 'Launcher output must stay inside runtime/launcher.'
    }
}
$utf8 = New-Object Text.UTF8Encoding($false)
function Write-State([string]$status,[string]$title,[string]$detail) {
    $value = @{ status=$status; title=$title; detail=$detail; action=$Action; timestamp=[DateTimeOffset]::Now.ToString('o'); log=$LogPath }
    [IO.File]::WriteAllText($StatePath,($value | ConvertTo-Json -Compress),$utf8)
}
try {
    if ($Action -eq 'ReleaseGpu') {
        Write-State 'running' '正在释放模型显存' '正在检查任务队列；运行中的任务会保留。'
        & "$root\.host-venv\Scripts\python.exe" "$PSScriptRoot\release_comfy_memory.py" *>&1 | Out-File -LiteralPath $LogPath -Encoding utf8
        if ($LASTEXITCODE -ne 0) { throw 'GPU memory release was not completed.' }
        $release = Get-Content -LiteralPath $LogPath -Raw | ConvertFrom-Json
        if ($release.status -eq 'offline') {
            Write-State 'done' 'ComfyUI 未运行' '无需释放模型显存；打开 Claude 不会启动 ComfyUI。'
        } else {
            Write-State 'done' '已请求卸载模型' 'ComfyUI 将在空闲时清理模型缓存；进程和已生成文件保留。'
        }
        exit 0
    }
    Write-State 'running' '正在准备沙箱' '正在检查网络、隔离设置和本机服务。首次启动可能需要一分钟。'
    $mode = if ($Action -eq 'Code') { 'Check' } else { $Action }
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$PSScriptRoot\Start-ArizonaSandbox.ps1" -Mode $mode *>&1 |
        Out-File -LiteralPath $LogPath -Encoding utf8
    if ($LASTEXITCODE -ne 0) { throw ('Sandbox preparation exited with code ' + $LASTEXITCODE) }
    if ($Action -eq 'Code') {
        Write-State 'running' '正在打开 Claude Code' '环境检查已通过，正在打开交互式终端。'
        $terminal = Start-Process -FilePath "$PSHOME\powershell.exe" -WindowStyle Normal -PassThru -WorkingDirectory $root -ArgumentList ('-NoProfile -ExecutionPolicy Bypass -File "' + $PSScriptRoot + '\Open-ClaudeCodeTerminal.ps1"')
        Start-Sleep -Milliseconds 1500
        $terminal.Refresh()
        if ($terminal.HasExited -and $terminal.ExitCode -ne 0) { throw 'Claude Code terminal exited before startup.' }
    }
    switch ($Action) {
        'Check' { Write-State 'done' '环境已就绪' '网络与隔离检查已通过。ComfyUI 会在生成任务需要时启动。' }
        'ClaudeApp' { Write-State 'done' 'Claude 已启动' '请查看独立的 Claude 网页窗口；它使用沙箱的网络和浏览器资料。' }
        'Browser' { Write-State 'done' '沙箱浏览器已启动' '请查看标题带 claude-az 的 Linux Chrome 窗口。' }
        'Code' { Write-State 'done' 'Claude Code 已启动' '请在新打开的交互式终端中使用；首次使用时由你完成登录。' }
    }
    exit 0
} catch {
    ($_ | Out-String) | Out-File -LiteralPath $LogPath -Append -Encoding utf8
    $detail = '启动没有完成。点击“查看日志”查看原因，修复后可以重试。'
    $log = if (Test-Path -LiteralPath $LogPath) { Get-Content -LiteralPath $LogPath -Raw } else { '' }
    if ($log -match 'expected_egress.{0,8}false|startup gate failed') { $detail = '沙箱启动校验未通过，已停止打开应用。请查看日志中的失败项目。' }
    elseif ($log -match 'already running|already.*progress') { $detail = '另一项启动或网络检查正在进行，请稍候再试。' }
    elseif ($log -match 'Windows WSL guard did not pass|Firewall synchronization was not completed|requires elevation|Initial guard rules are missing') { $detail = '网络保护检查未完成。若出现 Windows 授权提示，请完成授权后重试。' }
    elseif ($log -match 'gpu_jobs_active|comfyui_busy_with_existing_job') { $detail = '仍有 GPU 任务运行或排队，未卸载模型。任务结束后再试。' }
    elseif ($log -match 'gateway_unavailable_run_environment_check') { $detail = '本机服务尚未运行，请先点击“检查并准备环境”。' }
    Write-State 'failed' '启动未完成' $detail
    exit 1
}
