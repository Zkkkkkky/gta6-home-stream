# Sunshine owns only this watcher. The user's launcher and game stay independent.
[CmdletBinding()]
param([string]$ConfigPath)
$ErrorActionPreference = 'Stop'
# Start before loading the launcher code. The first RTSP sockets can be brief.
# Neither tests that dot-source this script nor standalone invocations need a badge.
$script:fromSunshine = $MyInvocation.InvocationName -ne '.' -and $env:SUNSHINE_APP_NAME -eq 'GTA6'
if ($script:fromSunshine) {
    try {
        $sessionLog = Join-Path $env:LOCALAPPDATA 'GTA6Home\Sunshine\config\sunshine.log'
        $configDir = Split-Path $sessionLog
        if (Test-Path -LiteralPath (Join-Path $configDir 'home-vibepollo')) {
            $sessionLog = (Get-ChildItem -LiteralPath (Join-Path $configDir 'logs') -File -Filter 'sunshine-*.log' |
                Where-Object { $_.Name -match '^sunshine-\d{8}-\d{6}-\d{3}\.log$' } |
                Sort-Object Name -Descending | Select-Object -First 1).FullName
        }
        $offset = [IO.FileInfo]::new($sessionLog).Length
        $badge = Join-Path $PSScriptRoot 'stream_badge.py'
        $start = [Diagnostics.ProcessStartInfo]::new()
        $start.FileName = (Get-Command pythonw.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
        $start.Arguments = '-B "' + $badge + '" ' + $PID + ' ' + $offset + ' "' + [IO.Path]::GetFileName($sessionLog) + '"'
        $start.WorkingDirectory = $PSScriptRoot
        $start.UseShellExecute = $false
        $start.CreateNoWindow = $true
        [Diagnostics.Process]::Start($start).Dispose()
    } catch { } # Optional diagnostics must never affect the game or launcher.
}
if (!$ConfigPath) { $ConfigPath = Join-Path (Split-Path $PSScriptRoot -Parent) 'launcher.json' }
. (Join-Path $PSScriptRoot 'Start-Vodka.ps1') -ConfigPath $ConfigPath
$settings = Read-LaunchConfig $ConfigPath
$script:dedicatedScreen = if ($script:fromSunshine) { Get-GameDisplay }
function Assert-GameOutput($Present) {
    if (!$Present.Invoke()) { throw 'Dedicated output lost. Releasing the stream.' }
}
function Wait-CheckedGameExit($Game, $Present, [int]$Timeout = 0) {
    if (!$Present) { return $Game.WaitForExit($Timeout) }
    # Check before blocking (especially after the hotkey loop) and after
    # every slice, including one in which the process itself exited.
    Assert-GameOutput $Present
    for ($elapsed = 0; !$Timeout -or $elapsed -lt $Timeout; $elapsed += 250) {
        $exited = $Game.WaitForExit(250)
        Assert-GameOutput $Present
        if ($exited) { return $true }
    }
    return $false
}
function Wait-TrackedGame($Game, $Config, $Present) {
    if ($script:fromSunshine -and [IO.Path]::IsPathRooted($Config.Game)) {
        try {
            if (!('HomeStream.GameExit' -as [type])) {
                Add-Type -Path (Join-Path $PSScriptRoot 'GameExit.cs')
            }
            $server = Join-Path $env:LOCALAPPDATA 'GTA6Home\Sunshine\sunshine.exe'
            if ($script:dedicatedScreen) {
                [HomeStream.GameExit]::Wait($Game, $Config.Game, $Config.Launcher, $server,
                    $script:dedicatedScreen.ExitCheck(), $Present)
            } else {
                [HomeStream.GameExit]::Wait($Game, $Config.Game, $Config.Launcher, $server)
            }
        } catch { } # If registration or validation fails, retain normal watcher behavior.
    }
    if ($script:dedicatedScreen) {
        [void](Wait-CheckedGameExit $Game $Present)
    } else {
        $Game.WaitForExit()
    }
}
function Wait-GameSession($Config) {
    $present = if ($script:dedicatedScreen) { $script:dedicatedScreen.PresentCheck() }
    $timer = [Diagnostics.Stopwatch]::StartNew()
    $limit = [Math]::Max(120, $Config.Timeout + 20)
    $seen = $false
    do {
        if ($present) { Assert-GameOutput $present }
        $game = Find-RunningApp $Config.Game
        if ($game) {
            try {
                # Some launchers briefly run the same EXE to prepare the game.
                # Never mistake this short-lived helper for the actual game.
                if ($game.MainWindowHandle -eq [IntPtr]::Zero -and (Wait-CheckedGameExit $game $present 4500)) {
                    Write-LaunchLog "Ignoring transient game process $($game.Id)."
                    continue
                }
                Write-LaunchLog "Watching game PID $($game.Id) until exit."
                Wait-TrackedGame $game $Config $present
            } catch {
                if ($present) { Assert-GameOutput $present }
                if (!$game.HasExited) { throw }
            }
            $seen = $true
            $timer.Restart()
            $limit = 4
        }
        if ($present) { Start-Sleep -Milliseconds 250 }
        else { Start-Sleep -Milliseconds 500 }
    } while ($timer.Elapsed.TotalSeconds -lt $limit)
    if ($seen) { Write-LaunchLog 'Game exited. Releasing the stream.' }
    else { Write-LaunchLog 'No game appeared before the connection timeout. Releasing the stream.' }
}
if ($MyInvocation.InvocationName -ne '.') { Wait-GameSession $settings }
