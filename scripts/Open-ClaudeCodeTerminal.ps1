[CmdletBinding()]
param(
    [string]$ProjectDir = '/home/dev/workspace',
    [switch]$BashOnly
)
$ErrorActionPreference = 'Stop'
if ($ProjectDir -notmatch '^/home/dev/workspace(/[A-Za-z0-9_.-]+)*$') {
    $ProjectDir = '/home/dev/workspace'
}
$leaf = if ($ProjectDir -eq '/home/dev/workspace') { 'workspace' } else { ($ProjectDir -split '/')[-1] }
$title = if ($BashOnly) { "Sandbox Shell · $leaf" } else { "Claude Code · $leaf" }
$targetCmd = if ($BashOnly) { '/bin/bash -l' } else { '/usr/local/bin/claude' }

$wt = Get-Command wt.exe -ErrorAction SilentlyContinue
if ($wt) {
    $safeTitle = $title.Replace('"', '')
    if ($BashOnly) {
        $wtArgs = "-w 0 new-tab --title `"$safeTitle`" wsl.exe -d claude-az -u dev --cd `"$ProjectDir`""
    } else {
        $wtArgs = "-w 0 new-tab --title `"$safeTitle`" wsl.exe -d claude-az -u dev --cd `"$ProjectDir`" --exec /usr/local/bin/claude"
    }
    Start-Process -FilePath $wt.Source -ArgumentList $wtArgs
    exit 0
}

$Host.UI.RawUI.WindowTitle = $title
if ($BashOnly) {
    & wsl.exe -d claude-az -u dev --cd $ProjectDir
} else {
    & wsl.exe -d claude-az -u dev --cd $ProjectDir --exec /usr/local/bin/claude
}
if ($LASTEXITCODE -ne 0) {
    Write-Host ('Exited with code ' + $LASTEXITCODE) -ForegroundColor Yellow
    $null = Read-Host 'Press Enter to close'
    exit 1
}
