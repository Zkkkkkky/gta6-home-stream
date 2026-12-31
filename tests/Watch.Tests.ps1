# Test the startup helper and replacement process without touching any real games.
$ErrorActionPreference = 'Stop'
# Load just the functions. Never read a local launcher or start the badge.
$tokens = $errors = $null
$watch = [Management.Automation.Language.Parser]::ParseFile(
    (Join-Path (Split-Path $PSScriptRoot -Parent) 'scripts\Watch-Game.ps1'), [ref]$tokens, [ref]$errors)
if ($errors) { throw $errors[0] }
foreach ($node in $watch.EndBlock.Statements) {
    if ($node -is [Management.Automation.Language.FunctionDefinitionAst]) {
        . ([scriptblock]::Create($node.Extent.Text))
    }
}
$settings = [pscustomobject]@{ Game='tequila.exe'; Timeout=90 }
$script:fromSunshine = $false
$script:dedicatedScreen = $null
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

$script:dedicatedScreen = [pscustomobject]@{ Created = 0 }
$script:dedicatedScreen | Add-Member -MemberType ScriptMethod -Name PresentCheck -Value {
    $this.Created++
    return [Func[bool]] {
        if (!$script:online) { $script:lost = $true }
        $script:online = $true # The screen reappears immediately after one failed poll.
        return !$script:lost
    }
}
function Find-RunningApp($Executable) {
    if (++$script:lookups -gt 1) { throw 'Continued polling after losing the screen' }
    return $script:candidate
}
function Assert-StreamReleased([scriptblock]$Action) {
    try { & $Action }
    catch {
        if ($_.Exception.Message -notlike '*Dedicated output lost*') { throw }
        return
    }
    throw 'Stream continued after losing the screen'
}
foreach ($window in @([IntPtr]::Zero,[IntPtr]10)) {
    foreach ($exited in @($false,$true)) {
        $script:online = $true
        $script:lost = $false
        $script:lookups = 0
        $script:dedicatedScreen.Created = 0
        $script:candidate = [pscustomobject]@{
            Id=104; MainWindowHandle=$window; HasExited=$false; Finish=$exited; Waits=0
        }
        $script:candidate | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value {
            $this.Waits++
            if ($args[0] -ne 250 -or $this.Waits -gt 2) { throw 'Missed output check' }
            if ($this.Waits -eq 2) {
                $script:online = $false
                $this.HasExited = $this.Finish
            }
            return $this.HasExited
        }
        Assert-StreamReleased { Wait-GameSession $settings }
        if ($script:dedicatedScreen.Created -ne 1 -or $script:candidate.Waits -ne 2 -or !$script:online) {
            throw "Expected one persistent guard and two short waits, window=$window exited=$exited"
        }
    }
}

# Simulate the C# hotkey loop seeing the loss first. No extra sleep or wait
# is allowed when control returns to the regular process watcher.
$script:lost = $false
$script:online = $false
$present = $script:dedicatedScreen.PresentCheck()
if ($present.Invoke()) { throw 'Fixture did not report display loss' }
Assert-StreamReleased { Wait-TrackedGame $script:candidate $settings $present }
if ($script:candidate.Waits -ne 2) { throw 'Waited after the hotkey loop observed a loss' }
Write-Host 'Dedicated display checks passed for startup, gameplay and simultaneous process exit.'
