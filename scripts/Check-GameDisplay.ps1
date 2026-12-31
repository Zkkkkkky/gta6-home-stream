# Synchronous, non-elevated Vibepollo preparation step before accepting a stream.
# Windows PowerShell 5.1. No app startup and no screen pixels are read here.
$ErrorActionPreference='Stop'

function Get-GameDisplay([switch]$Required,[switch]$CheckCapture) {
    $dir=Join-Path $env:LOCALAPPDATA 'GTA6Home\Sunshine\config'
    $file=Join-Path $dir 'home-display.json'
    if (!(Test-Path -LiteralPath $file -PathType Leaf)) {
        if ($Required) { throw 'Dedicated display binding missing' }
        return
    }
    $target=Get-Content -LiteralPath $file -Raw -Encoding UTF8 | ConvertFrom-Json
    $id=[guid]::ParseExact($target.device_id,'B').ToString('B')
    if ($id -eq [guid]::Empty.ToString('B')) { throw 'Missing display ID' }
    if (!('HomeStream.GameDisplay' -as [type])) {
        Add-Type -Path (Join-Path $PSScriptRoot 'GameDisplay.cs')
    }
    $screen=[HomeStream.GameDisplay]::Resolve($target.monitor_device_path)
    if ($CheckCapture) {
        $profile=Get-Content -LiteralPath (Join-Path $dir 'sunshine.conf') -Encoding UTF8
        $outputs=@($profile | Where-Object { $_ -match '^\s*output_name\s*=' })
        if ($outputs.Count -ne 1 -or ($outputs[0] -split '=',2)[1].Trim() -ne $id) {
            throw 'Dedicated display selection changed'
        }
        $apps=(Get-Content -LiteralPath (Join-Path $dir 'apps.json') -Raw -Encoding UTF8|ConvertFrom-Json).apps
        if (@($apps).Count -ne 1 -or $apps[0].name -ne 'GTA6' -or $apps[0].'display-output' -ne $id) {
            throw 'Unexpected game output'
        }
        if (!('HomeStream.DisplayProbe' -as [type])) {
            Add-Type -Path (Join-Path $PSScriptRoot 'DisplayProbe.cs')
        }
        if (![HomeStream.DisplayProbe]::CanDuplicate($screen.Name)) { throw 'Dedicated display is not capturable' }
        $current=[HomeStream.GameDisplay]::Resolve($target.monitor_device_path)
        if ($current.Name -ne $screen.Name) { throw 'Display layout changed during capture check' }
    }
    return $screen
}

if ($MyInvocation.InvocationName -ne '.') {
    try {
        $display=Get-GameDisplay -Required -CheckCapture
        Write-Output "Verified dedicated capture $($display.Name) $($display.Width)x$($display.Height)"
    } catch {
        $msg='{0:yyyy-MM-dd HH:mm:ss} Dedicated screen unavailable. Stream blocked. {1}' -f (Get-Date),$_.Exception.Message
        [IO.File]::AppendAllText((Join-Path (Split-Path $PSScriptRoot -Parent) 'runtime\launch.log'),$msg+[Environment]::NewLine)
        exit 1
    }
}
