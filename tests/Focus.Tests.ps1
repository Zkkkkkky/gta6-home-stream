# No native calls or real processes. Compile the production declarations only.
$ErrorActionPreference = 'Stop'
. (Join-Path (Split-Path $PSScriptRoot -Parent) 'scripts\Start-Vodka.ps1') -DryRun
Get-WindowApi | Out-Null
Add-Type -TypeDefinition @'
using System;
public static class FakeGameWindow {
    public static bool icon, visible, firstSuccess, lostGame, full, actualActivation;
    public static IntPtr front;
    public static string calls;
    public static bool IsIconic(IntPtr h) { return h == (IntPtr)11 && icon; }
    public static bool IsWindowVisible(IntPtr h) { return h == (IntPtr)22 && visible; }
    public static IntPtr GetForegroundWindow() { return front; }
    public static uint Owner(IntPtr h) {
        if (h == (IntPtr)11) return 101;
        return (h == (IntPtr)22 && !lostGame) ? 202u : 303u;
    }
    public static bool SetForegroundWindow(IntPtr h) {
        calls += "focus" + h + " ";
        if (actualActivation) front = h;
        return firstSuccess || calls.Contains("show22:9 ");
    }
    public static bool IsDesktop(IntPtr h) { return h == (IntPtr)44; }
    public static bool CoversMonitor(IntPtr h) { return full && h == (IntPtr)22; }
    public static bool ShowWindowAsync(IntPtr h, int cmd) {
        calls += "show" + h + ":" + cmd + " ";
        if (h == (IntPtr)11 && cmd == 6) { front = (IntPtr)22; }
        return true;
    }
    public static IntPtr LauncherWindow(uint pid, string title) {
        return pid == 101 && title == "TEQUILA" ? (IntPtr)11 : IntPtr.Zero;
    }
}
'@
function Get-WindowApi { return [FakeGameWindow] }
function Get-Process([int]$Id) {
    if ($Id -ne 101) { throw 'Unexpected owner lookup.' }
    # The launcher reports 15 as its main window, while its real foreground HWND is 11.
    return [pscustomobject]@{ Id = 101; Path = $launcherPath; MainWindowHandle = [IntPtr]15 }
}
function Start-Sleep([int]$Milliseconds) {
    if ($Milliseconds -eq $switchAfter) { [FakeGameWindow]::front = [IntPtr]33 }
    if ($lostDuringWait) { [FakeGameWindow]::lostGame = $true }
}
function Write-LaunchLog([string]$Message) {}
function Assert-Focus([string]$Name, [string]$Expected, $Config) {
    [FakeGameWindow]::calls = ''
    Show-LaunchWindow $game $Config
    $actual = [FakeGameWindow]::calls.Trim()
    if ($actual -ne $Expected) { throw "$Name expected '$Expected', got '$actual'" }
    $script:checks++
}

$script:checks = 0
$launcherPath = 'C:\Fixture\menu.exe'
$cfg = [pscustomobject]@{ Launcher = $launcherPath }
$game = [pscustomobject]@{ Id = 202; MainWindowHandle = [IntPtr]22; HasExited = $false }
$game | Add-Member -MemberType ScriptMethod -Name Refresh -Value {}
[FakeGameWindow]::front = [IntPtr]11
[FakeGameWindow]::icon = $true
[FakeGameWindow]::visible = $true
$switchAfter = 0
$lostDuringWait = $false
Assert-Focus 'restore only the game from the actual minimized foreground window' 'focus22 show22:6 show22:9 focus22' $cfg
Assert-Focus 'launcher calls have no fallback' 'focus22' $null
[FakeGameWindow]::firstSuccess = $true
Assert-Focus 'initial success' 'focus22' $cfg
[FakeGameWindow]::firstSuccess = $false
[FakeGameWindow]::icon = $false
Assert-Focus 'launcher not minimized' 'focus22' $cfg
[FakeGameWindow]::icon = $true
[FakeGameWindow]::visible = $false
Assert-Focus 'game not visible' 'focus22' $cfg
[FakeGameWindow]::visible = $true
$launcherPath = 'C:\WrongFolder\menu.exe'
Assert-Focus 'same name with wrong path' 'focus22' $cfg
$launcherPath = $cfg.Launcher
$switchAfter = 400
Assert-Focus 'user switched after minimize' 'focus22 show22:6 show22:4' $cfg
[FakeGameWindow]::front = [IntPtr]11
$switchAfter = 300
Assert-Focus 'user switched after restore' 'focus22 show22:6 show22:9' $cfg
[FakeGameWindow]::front = [IntPtr]11
$switchAfter = 0
$lostDuringWait = $true
Assert-Focus 'handle changed owner during wait' 'focus22 show22:6' $cfg
$game.MainWindowHandle = [IntPtr]::Zero
Assert-Focus 'missing game window' '' $cfg
$game.MainWindowHandle = [IntPtr]22
$lostDuringWait = $false
[FakeGameWindow]::lostGame = $false
[FakeGameWindow]::icon = $false
[FakeGameWindow]::front = [IntPtr]11
$menu = [pscustomobject]@{ Id=101; ProcessName='tequila-launcher'; MainWindowHandle=[IntPtr]15 }
$tequila = [pscustomobject]@{ Launcher='C:\Fixture\tequila-launcher.exe'; Mode='invokeButton' }
function Find-RunningApp($Executable) { if ($Executable -eq $tequila.Launcher) { return $menu } }
if ((Get-LauncherHandle $menu) -ne [IntPtr]11) { throw 'Selected auxiliary Tao window' }
$script:checks++
Assert-Focus 'minimize only own menu' 'focus22 show11:6' $tequila
[FakeGameWindow]::front = [IntPtr]33
Assert-Focus 'another app in foreground' 'focus22' $tequila
[FakeGameWindow]::front = [IntPtr]11
$tequila.Mode = 'focusOnly'
Assert-Focus 'manual mode leaves the launcher open' 'focus22' $tequila

$tequila.Mode = 'invokeButton'
$tequila | Add-Member -NotePropertyName Game -NotePropertyValue 'C:\Fixture\tequila.exe'
$game | Add-Member -NotePropertyName Path -NotePropertyValue $tequila.Game
$script:sequence = @()
function Start-Sleep([int]$Milliseconds) {
    if ($Milliseconds -ne 250) { return }
    $script:sample++
    if ($script:sample -le $script:sequence.Count) {
        $state = $script:sequence[$script:sample - 1]
        [FakeGameWindow]::front = [IntPtr][int]$state[0]
        [FakeGameWindow]::full = [bool]$state[1]
        [FakeGameWindow]::lostGame = [bool]$state[2]
    }
}
function Write-LaunchLog([string]$Message) { $script:result = $Message }
function Assert-Presentation($Name, $Events, $Expected, $LogPattern) {
    $script:sample = 0
    $script:result = ''
    $script:sequence = $Events
    [FakeGameWindow]::calls = ''
    [FakeGameWindow]::lostGame = $false
    Confirm-TequilaPresentation $game $tequila
    if ([FakeGameWindow]::calls.Trim() -ne $Expected -or $script:result -notmatch $LogPattern) {
        throw "$Name calls=$([FakeGameWindow]::calls), log=$script:result"
    }
    $script:checks++
}
[FakeGameWindow]::actualActivation = $true
Assert-Presentation 'ready before mode switch' @(@(22,0),@(22,0),@(22,1)) '' 'Verified'
Assert-Presentation 'menu returns after ready' @(@(22,0),@(22,1),@(11,1)) 'focus22' 'Verified'
Assert-Presentation 'desktop returns after ready' @(@(22,0),@(22,1),@(44,1)) 'focus22' 'Verified'
Assert-Presentation 'another app must not be interrupted' @(@(22,1),@(33,1),@(11,1)) '' 'Another window'
Assert-Presentation 'recycled game handle' @(@(22,0),@(11,1,1)) '' 'not confirmed'
Assert-Presentation 'windowed choice stays windowed' @(@(11,0),@(11,0)) '' 'fullscreen=False'
[FakeGameWindow]::actualActivation = $false
Assert-Presentation 'bounded retry when Windows denies focus' @(@(44,1),@(44,1)) 'focus22 focus22' 'not confirmed'
$game.Path = 'C:\Other\tequila.exe'
Assert-Presentation 'no changes for unmatched path' @(@(11,1),@(11,1)) '' '^$'
Write-Host "Focus tests passed ($script:checks assertions)."
