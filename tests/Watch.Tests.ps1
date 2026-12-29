# Test the startup helper and replacement process without touching any real games.
$ErrorActionPreference = 'Stop'
. (Join-Path (Split-Path $PSScriptRoot -Parent) 'scripts\Watch-Game.ps1')
$script:events = @()
$script:next = 0
$fake = @()
foreach ($id in @(101,102,103)) {
    $proc = [pscustomobject]@{ Id=$id; MainWindowHandle=[IntPtr]::Zero; HasExited=$true }
    $proc | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value {
        if ($args.Count) { return $this.Id -eq 101 }
        $script:events += "wait:$($this.Id)"
    }
    $fake += $proc
}
function Find-RunningApp($Executable) {
    if ($script:next -lt 3) {
        $app = $fake[$script:next]
        $script:next += 1
        return $app
    }
}
function Write-LaunchLog($Message) { $script:events += $Message }
Wait-GameSession $settings
if ($events.Count -ne 6 -or $events[0] -notlike '*transient*101*' -or
    $events[2] -ne 'wait:102' -or $events[4] -ne 'wait:103' -or $events[5] -notlike '*Releasing*') {
    throw "Unexpected watcher sequence: $events"
}
Write-Host 'Transient helper and replacement game checks passed.'
