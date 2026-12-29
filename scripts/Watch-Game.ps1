# Sunshine owns only this watcher. The user's launcher and game stay independent.
[CmdletBinding()]
param([string]$ConfigPath)
$ErrorActionPreference = 'Stop'
if (!$ConfigPath) { $ConfigPath = Join-Path (Split-Path $PSScriptRoot -Parent) 'launcher.json' }
. (Join-Path $PSScriptRoot 'Start-Vodka.ps1') -ConfigPath $ConfigPath
$settings = Read-LaunchConfig $ConfigPath
function Wait-GameSession($Config) {
    $timer = [Diagnostics.Stopwatch]::StartNew()
    $limit = [Math]::Max(120, $Config.Timeout + 20)
    $seen = $false
    do {
        $game = Find-RunningApp $Config.Game
        if ($game) {
            try {
                # Some launchers briefly run the same EXE to prepare the game.
                # Never mistake this short-lived helper for the actual game.
                if ($game.MainWindowHandle -eq [IntPtr]::Zero -and $game.WaitForExit(4500)) {
                    Write-LaunchLog "Ignoring transient game process $($game.Id)."
                    continue
                }
                Write-LaunchLog "Watching game PID $($game.Id) until exit."
                $game.WaitForExit()
            } catch {
                if (!$game.HasExited) { throw }
            }
            $seen = $true
            $timer.Restart()
            $limit = 4
        }
        Start-Sleep -Milliseconds 500
    } while ($timer.Elapsed.TotalSeconds -lt $limit)
    if ($seen) { Write-LaunchLog 'Game exited. Releasing the stream.' }
    else { Write-LaunchLog 'No game appeared before the connection timeout. Releasing the stream.' }
}
if ($MyInvocation.InvocationName -ne '.') { Wait-GameSession $settings }
