#requires -Version 7.0
param([switch]$ShortcutOnly)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = (Get-Command pythonw.exe -ErrorAction Stop).Source
$installation = Join-Path $env:LOCALAPPDATA 'GTA6Home'
$sunshine = Join-Path $installation 'Sunshine\sunshine.exe'
$archive = Join-Path $root 'runtime\downloads\Sunshine.zip'
function Get-ReleaseFile($path, $url, $hash) {
    if (!(Test-Path -LiteralPath $path)) {
        New-Item -ItemType Directory -Path (Split-Path -Parent $path) -Force | Out-Null
        Invoke-WebRequest -Uri $url -OutFile $path
    }
    if ((Get-FileHash -Algorithm SHA256 -LiteralPath $path).Hash -ne $hash) {
        throw "SHA-256 mismatch: $path"
    }
}
if (!$ShortcutOnly) {
    Get-ReleaseFile $archive 'https://github.com/SunshineStream/Sunshine/releases/download/v2026.914.233613/Sunshine-Windows-AMD64-lite.zip' '233008e46f4c0e501a586cbfd6c4fd4a4c0d414a0b5fc7f13c070eb92ec3824b'
    if (!(Test-Path -LiteralPath $sunshine)) {
        Expand-Archive -LiteralPath $archive -DestinationPath $installation
    }
    & (Join-Path $PSScriptRoot 'Firewall.ps1')
    & (Join-Path $PSScriptRoot 'UpdateFirewall.ps1') -Pythonw $python
    & (Join-Path (Split-Path $python) 'python.exe') (Join-Path $PSScriptRoot 'host.py') start
    if ($LASTEXITCODE -ne 0) { throw 'Sunshine did not start.' }
}
if (!(Test-Path -LiteralPath $sunshine)) { throw 'Install Sunshine first.' }
$desktop = [Environment]::GetFolderPath('Desktop')
$shell = New-Object -ComObject WScript.Shell
foreach ($dir in @($desktop, $root)) {
    $file = Join-Path $dir 'GTA6 家庭串流.lnk'
    $link = $shell.CreateShortcut($file)
    $argsText = '"' + (Join-Path $PSScriptRoot 'panel.py') + '"'
    if ((Test-Path -LiteralPath $file) -and $link.Arguments -ne $argsText) {
        throw "Shortcut already belongs to another program: $file"
    }
    $link.TargetPath = $python
    $link.Arguments = $argsText
    $link.WorkingDirectory = $root
    $link.Description = '家庭串流 · 手机配对与更换启动器'
    $link.IconLocation = "$sunshine,0"
    $link.Save()
    Write-Output $file
}
