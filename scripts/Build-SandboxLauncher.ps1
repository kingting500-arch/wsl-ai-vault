[CmdletBinding()]
param([switch]$InstallShortcuts)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$folder = Join-Path $root 'launcher'
$fwDir = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319'
$wpfDir = Join-Path $fwDir 'WPF'
$compiler = Join-Path $fwDir 'csc.exe'
if (-not (Test-Path -LiteralPath $compiler)) { throw 'The Windows .NET Framework compiler is unavailable.' }

# Gracefully close existing launcher instance if running so exe is unlocked
Get-Process -Name 'ClaudeSandbox' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 300

# Render a crisp, modern dark-obsidian + terracotta squircle icon with starburst motif
Add-Type -AssemblyName System.Drawing
$bmp = New-Object Drawing.Bitmap(256, 256)
$g = [Drawing.Graphics]::FromImage($bmp)
$g.SmoothingMode = [Drawing.Drawing2D.SmoothingMode]::HighQuality
$g.InterpolationMode = [Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
$g.PixelOffsetMode = [Drawing.Drawing2D.PixelOffsetMode]::HighQuality
$g.Clear([Drawing.Color]::Transparent)

function New-RoundedRect([float]$x, [float]$y, [float]$w, [float]$h, [float]$r) {
    $path = New-Object Drawing.Drawing2D.GraphicsPath
    $d = $r * 2
    $path.AddArc($x, $y, $d, $d, 180, 90)
    $path.AddArc($x + $w - $d, $y, $d, $d, 270, 90)
    $path.AddArc($x + $w - $d, $y + $h - $d, $d, $d, 0, 90)
    $path.AddArc($x, $y + $h - $d, $d, $d, 90, 90)
    $path.CloseFigure()
    return $path
}

$outer = New-RoundedRect 12 12 232 232 54
$bgBrush = New-Object Drawing.Drawing2D.LinearGradientBrush(
    (New-Object Drawing.PointF(0, 0)),
    (New-Object Drawing.PointF(256, 256)),
    [Drawing.Color]::FromArgb(255, 36, 34, 31),
    [Drawing.Color]::FromArgb(255, 20, 20, 19)
)
$g.FillPath($bgBrush, $outer)
$borderPen = New-Object Drawing.Pen([Drawing.Color]::FromArgb(255, 217, 119, 87), 6)
$g.DrawPath($borderPen, $outer)

# Draw Anthropic-inspired 8-ray warm terracotta starburst in center
$sparkPen = New-Object Drawing.Pen([Drawing.Color]::FromArgb(255, 224, 126, 93), 18)
$sparkPen.StartCap = [Drawing.Drawing2D.LineCap]::Round
$sparkPen.EndCap = [Drawing.Drawing2D.LineCap]::Round
$cx = 128.0; $cy = 128.0
for ($i = 0; $i -lt 6; $i++) {
    $angle = ($i * 30.0) * [Math]::PI / 180.0
    $r = if ($i % 2 -eq 0) { 66.0 } else { 52.0 }
    $dx = [float]([Math]::Cos($angle) * $r)
    $dy = [float]([Math]::Sin($angle) * $r)
    $g.DrawLine($sparkPen, $cx - $dx, $cy - $dy, $cx + $dx, $cy + $dy)
}
$coreBrush = New-Object Drawing.SolidBrush([Drawing.Color]::FromArgb(255, 248, 238, 228))
$g.FillEllipse($coreBrush, 112, 112, 32, 32)

# Write valid PNG-compressed Vista/Win11 high-DPI ICO (256x256 + 48x48 + 32x32 + 16x16)
$iconPath = Join-Path $folder 'ClaudeSandbox.ico'
$sizes = @(256, 48, 32, 16)
$pngBuffers = New-Object System.Collections.Generic.List[byte[]]
foreach ($sz in $sizes) {
    $sub = New-Object Drawing.Bitmap($sz, $sz)
    $sg = [Drawing.Graphics]::FromImage($sub)
    $sg.SmoothingMode = [Drawing.Drawing2D.SmoothingMode]::HighQuality
    $sg.InterpolationMode = [Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
    $sg.DrawImage($bmp, 0, 0, $sz, $sz)
    $ms = New-Object IO.MemoryStream
    $sub.Save($ms, [Drawing.Imaging.ImageFormat]::Png)
    $pngBuffers.Add($ms.ToArray())
    $ms.Dispose(); $sg.Dispose(); $sub.Dispose()
}
$coreBrush.Dispose(); $sparkPen.Dispose(); $borderPen.Dispose(); $bgBrush.Dispose(); $outer.Dispose(); $g.Dispose(); $bmp.Dispose()

$fs = [IO.File]::Create($iconPath)
$bw = New-Object IO.BinaryWriter($fs)
$bw.Write([uint16]0); $bw.Write([uint16]1); $bw.Write([uint16]$sizes.Count)
$offset = 6 + (16 * $sizes.Count)
for ($i = 0; $i -lt $sizes.Count; $i++) {
    $sz = $sizes[$i]
    $dimByte = if ($sz -eq 256) { [byte]0 } else { [byte]$sz }
    $len = $pngBuffers[$i].Length
    $bw.Write($dimByte); $bw.Write($dimByte); $bw.Write([byte]0); $bw.Write([byte]0)
    $bw.Write([uint16]1); $bw.Write([uint16]32)
    $bw.Write([uint32]$len); $bw.Write([uint32]$offset)
    $offset += $len
}
for ($i = 0; $i -lt $pngBuffers.Count; $i++) { $bw.Write($pngBuffers[$i]) }
$bw.Flush(); $bw.Dispose(); $fs.Dispose()

$exe = Join-Path $folder 'ClaudeSandbox.exe'
$refs = @(
    "/reference:$wpfDir\PresentationFramework.dll",
    "/reference:$wpfDir\PresentationCore.dll",
    "/reference:$wpfDir\WindowsBase.dll",
    "/reference:$fwDir\System.Xaml.dll",
    "/reference:$fwDir\System.Windows.Forms.dll",
    "/reference:$fwDir\System.Drawing.dll",
    "/reference:$fwDir\System.Web.Extensions.dll"
)
& $compiler /nologo /target:winexe /optimize+ /codepage:65001 "/out:$exe" "/win32icon:$iconPath" "/win32manifest:$folder\app.manifest" @refs "$folder\ClaudeSandbox.cs"
if ($LASTEXITCODE -ne 0) { throw 'ClaudeSandbox Studio compilation failed.' }

if ($InstallShortcuts) {
    $desktop = [Environment]::GetFolderPath('Desktop')
    $programs = Join-Path ([Environment]::GetFolderPath('Programs')) 'Arizona Sandbox'
    [IO.Directory]::CreateDirectory($programs) | Out-Null

    # Remove legacy duplicate desktop shortcuts so desktop only has ONE clean unified icon
    foreach ($oldName in @('Claude（沙箱）.lnk', 'Claude 沙箱管理.lnk')) {
        $oldDesktop = Join-Path $desktop $oldName
        if (Test-Path -LiteralPath $oldDesktop) { Remove-Item -LiteralPath $oldDesktop -Force }
    }

    $shell = New-Object -ComObject WScript.Shell
    $links = @(
        @{ Path=(Join-Path $desktop 'Claude Sandbox.lnk'); Arguments=''; Description='Claude Sandbox Studio — 美区防关联工作台与本机 GPU 控制台' },
        @{ Path=(Join-Path $programs 'Claude Sandbox Studio.lnk'); Arguments=''; Description='打开 Claude Sandbox Studio 控制台' },
        @{ Path=(Join-Path $programs 'Claude (直开聊天窗).lnk'); Arguments='--open-claude'; Description='准备环境并直接打开独立 Claude 聊天窗' }
    )
    foreach ($link in $links) {
        $shortcut = $shell.CreateShortcut($link.Path)
        $shortcut.TargetPath = $exe
        $shortcut.Arguments = $link.Arguments
        $shortcut.WorkingDirectory = $root
        $shortcut.IconLocation = $iconPath + ',0'
        $shortcut.Description = $link.Description
        $shortcut.Save()
    }
    $links | ForEach-Object { Write-Output $_.Path }
}
Write-Output $exe
