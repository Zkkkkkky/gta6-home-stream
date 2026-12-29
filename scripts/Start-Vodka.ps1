# Windows PowerShell 5.1. Run as a detached Sunshine command in the user's session.
[CmdletBinding()]
param(
    [string]$ConfigPath,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
if (!$ConfigPath) { $ConfigPath = Join-Path (Split-Path $PSScriptRoot -Parent) 'launcher.json' }
$launchLog = Join-Path (Split-Path $PSScriptRoot -Parent) 'runtime\launch.log'

function Write-LaunchLog([string]$Message) {
    $line = '{0:yyyy-MM-dd HH:mm:ss} {1}' -f (Get-Date), $Message
    if (!$DryRun) {
        [void][IO.Directory]::CreateDirectory((Split-Path $launchLog -Parent))
        [IO.File]::AppendAllText($launchLog, $line + [Environment]::NewLine)
    }
    Write-Host $line
}

function Resolve-LaunchPath([string]$Base, [string]$Path) {
    $path = [Environment]::ExpandEnvironmentVariables($Path)
    if (![IO.Path]::IsPathRooted($path)) { $path = Join-Path $Base $path }
    return [IO.Path]::GetFullPath($path)
}

function Read-LaunchConfig([string]$Path) {
    $file = Get-Item -LiteralPath $Path
    $json = Get-Content -Raw -LiteralPath $file.FullName -Encoding UTF8 | ConvertFrom-Json
    if (!$json.launcherPath -or !$json.gameProcess) { throw 'Set launcherPath and gameProcess.' }
    $exe = Resolve-LaunchPath $file.DirectoryName $json.launcherPath
    $dir = Split-Path $exe -Parent
    if ($json.workingDirectory) { $dir = Resolve-LaunchPath $dir $json.workingDirectory }
    if ([IO.Path]::GetExtension($exe) -ne '.exe' -or ![IO.File]::Exists($exe)) {
        throw "Launcher not found or not an EXE: $exe"
    }
    if (![IO.Directory]::Exists($dir)) { throw "Invalid working directory: $dir" }
    $game = [string]$json.gameProcess
    if ($game -match '[\\/]') { $game = Resolve-LaunchPath $dir $game }
    if ([IO.Path]::GetExtension($game) -ne '.exe') { throw 'gameProcess must be an EXE path or filename.' }
    $mode = 'focusOnly'
    if ($json.activation) { $mode = $json.activation }
    if ($mode -notin 'invokeButton','focusOnly','commandLine') { throw "Invalid activation: $mode" }
    if ($mode -eq 'invokeButton' -and (!$json.buttonId -or !$json.buttonNames)) {
        throw 'invokeButton requires buttonId and buttonNames.'
    }
    $timeout = 35
    if ($null -ne $json.waitSeconds) { $timeout = [int]$json.waitSeconds }
    if ($timeout -lt 1 -or $timeout -gt 300) { throw 'waitSeconds must be 1 to 300.' }
    [pscustomobject]@{
        Launcher = $exe; WorkingDirectory = $dir; Arguments = [string]$json.arguments
        Game = $game; Mode = $mode; ButtonId = [string]$json.buttonId
        ButtonNames = @($json.buttonNames); Timeout = $timeout
    }
}

function Find-RunningApp([string]$Executable) {
    $name = [IO.Path]::GetFileNameWithoutExtension($Executable)
    $session = [Diagnostics.Process]::GetCurrentProcess().SessionId
    foreach ($app in [Diagnostics.Process]::GetProcessesByName($name)) {
        if ($app.HasExited -or $app.SessionId -ne $session) { continue }
        if ([IO.Path]::IsPathRooted($Executable) -and $app.Path -ne $Executable) { continue }
        return $app
    }
}

function Get-WindowApi {
    if (!('HomeStream.Window' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
namespace HomeStream {
    public static class Window {
        [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr window);
        [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr window);
        [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
        [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr window, out uint pid);
        public static uint Owner(IntPtr window) {
            uint pid;
            return GetWindowThreadProcessId(window, out pid) == 0 ? 0 : pid;
        }
        [DllImport("user32.dll", CharSet=CharSet.Unicode)]
        static extern IntPtr FindWindowEx(IntPtr parent, IntPtr after, string className, string title);
        public static IntPtr LauncherWindow(uint pid, string title) {
            IntPtr h = IntPtr.Zero;
            // The Tao event target can become Process.MainWindowHandle while
            // the Tauri window is minimized. Only accept this launcher's own UI.
            while ((h = FindWindowEx(IntPtr.Zero, h, "Tauri Window", title)) != IntPtr.Zero) {
                if (Owner(h) == pid && IsWindowVisible(h)) return h;
            }
            return IntPtr.Zero;
        }
        [DllImport("user32.dll")] public static extern bool ShowWindowAsync(IntPtr window, int mode);
        [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr window);
    }
}
'@
    }
    return [HomeStream.Window]
}

function Get-LauncherHandle($App) {
    $default = $App.MainWindowHandle
    if ($App.ProcessName -notin 'tequila-launcher','vodka-launcher') { return $default }
    $title = if ($App.ProcessName -eq 'tequila-launcher') { 'TEQUILA' } else { 'VODKA' }
    $api = Get-WindowApi
    $window = $api::LauncherWindow($App.Id, $title)
    if ($window -ne [IntPtr]::Zero) { return $window }
    return $default
}

function Restore-GameFocus($Api, $App, $Handle, $Config) {
    # MainWindowHandle can point to the launcher's hidden helper instead of the
    # minimized foreground window. Only trust the actual foreground HWND and PID.
    $front = $Api::GetForegroundWindow()
    if ($front -eq [IntPtr]::Zero -or !$Api::IsIconic($front) -or
        !$Api::IsWindowVisible($Handle) -or $Api::IsIconic($Handle)) { return $false }
    $owner = $Api::Owner($front)
    if (!$owner -or $owner -eq $App.Id) { return $false }
    $launcher = Get-Process -Id $owner -ErrorAction SilentlyContinue
    if (!$launcher -or $launcher.Path -ne $Config.Launcher -or
        $App.HasExited -or $Api::Owner($Handle) -ne $App.Id -or
        $Api::GetForegroundWindow() -ne $front) { return $false }

    if (!$Api::ShowWindowAsync($Handle, 6)) { return $false }
    Start-Sleep -Milliseconds 400
    if ($App.HasExited -or $Api::Owner($Handle) -ne $App.Id) { return $false }
    $current = $Api::GetForegroundWindow()
    if ($current -ne $Handle -and ($current -ne $front -or
        $Api::Owner($current) -ne $owner -or !$Api::IsIconic($current))) {
        # A different application took focus. Undo our minimization without activating.
        [void]$Api::ShowWindowAsync($Handle, 4)
        return $false
    }
    [void]$Api::ShowWindowAsync($Handle, 9)
    Start-Sleep -Milliseconds 300
    if ($App.HasExited -or $Api::Owner($Handle) -ne $App.Id) { return $false }
    $current = $Api::GetForegroundWindow()
    if ($current -eq $Handle) { return $true }
    if ($current -ne $front -or $Api::Owner($current) -ne $owner -or
        !$Api::IsIconic($current)) { return $false }
    return $Api::SetForegroundWindow($Handle)
}

function Hide-CoveringLauncher($Api, $App, $Handle, $Config) {
    if ($Config.Mode -ne 'invokeButton' -or
        [IO.Path]::GetFileName($Config.Launcher) -notin 'tequila-launcher.exe','vodka-launcher.exe') {
        return $false
    }
    $front = $Api::GetForegroundWindow()
    if ($front -eq [IntPtr]::Zero -or $front -eq $Handle -or $Api::IsIconic($front)) { return $false }
    $launcher = Find-RunningApp $Config.Launcher
    if (!$launcher -or $Api::Owner($front) -ne $launcher.Id -or
        (Get-LauncherHandle $launcher) -ne $front -or !$Api::IsWindowVisible($Handle) -or
        $Api::IsIconic($Handle) -or $App.HasExited -or $Api::Owner($Handle) -ne $App.Id -or
        $Api::GetForegroundWindow() -ne $front) { return $false }
    # Only minimize the matching menu which still covers the game we just launched.
    if (!$Api::ShowWindowAsync($front, 6)) { return $false }
    Start-Sleep -Milliseconds 400
    return $Api::GetForegroundWindow() -eq $Handle
}

function Show-LaunchWindow($App, $GameConfig = $null) {
    $App.Refresh()
    $handle = if ($GameConfig) { $App.MainWindowHandle } else { Get-LauncherHandle $App }
    if ($handle -eq [IntPtr]::Zero -or $App.HasExited) { return }
    $api = Get-WindowApi
    if ($api::IsIconic($handle)) {
        [void]$api::ShowWindowAsync($handle, 9)
        Start-Sleep -Milliseconds 200
    }
    if ($api::SetForegroundWindow($handle)) { return }
    if ($GameConfig -and (Hide-CoveringLauncher $api $App $handle $GameConfig)) {
        Write-LaunchLog 'Game is in front after minimizing its launcher.'
        return
    }
    if ($GameConfig -and (Restore-GameFocus $api $App $handle $GameConfig)) {
        Write-LaunchLog 'Restored game focus from minimized launcher.'
        return
    }
    if ($GameConfig) {
        Start-Sleep -Milliseconds 500
        if ($api::GetForegroundWindow() -eq $handle) { return }
    }
    Write-LaunchLog 'Windows did not grant foreground focus. Select the window in the stream.'
}

function Find-PlayButton($Launcher, $Config) {
    # Only search descendants of the verified launcher window. No coordinates or global keys.
    $handle = Get-LauncherHandle $Launcher
    if ($handle -eq [IntPtr]::Zero -or $Launcher.HasExited -or
        (Get-WindowApi)::Owner($handle) -ne $Launcher.Id) { return }
    Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
    $root = [Windows.Automation.AutomationElement]::FromHandle($handle)
    $byId = [Windows.Automation.PropertyCondition]::new(
        [Windows.Automation.AutomationElement]::AutomationIdProperty, $Config.ButtonId)
    $button = $root.FindFirst([Windows.Automation.TreeScope]::Descendants, $byId)
    if (!$button) { return }
    $state = $button.Current
    if ($state.ControlType -eq [Windows.Automation.ControlType]::Button -and
        $state.IsEnabled -and !$state.IsOffscreen -and $state.Name -in $Config.ButtonNames) {
        return $button.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern)
    }
}

function New-PortableTequilaStartInfo($Config) {
    if ([IO.Path]::GetFileName($Config.Launcher) -ne 'tequila-launcher.exe') { return }
    $dir = Split-Path -Parent $Config.Launcher
    if (![IO.File]::Exists((Join-Path $dir 'tequila-portable.txt')) -or
        ![IO.File]::Exists((Join-Path $dir '启动龙舌兰.cmd'))) { return }

    # Match this portable installation's local shortcut without executing a batch
    # file or changing the environment of Sunshine, the desktop, or other launchers.
    $info = [Diagnostics.ProcessStartInfo]::new()
    $info.FileName = $Config.Launcher
    $info.Arguments = $Config.Arguments
    $info.WorkingDirectory = $Config.WorkingDirectory
    $info.UseShellExecute = $false
    $info.EnvironmentVariables['TEMP'] = Join-Path $dir 'temp'
    $info.EnvironmentVariables['TMP'] = $info.EnvironmentVariables['TEMP']
    $info.EnvironmentVariables['LARP_GAME_LANGUAGE'] = 'zh-CN'
    $info.EnvironmentVariables['LARP_CACHE_DIR'] = Join-Path $dir 'cache'
    $info.EnvironmentVariables['LARP_DATA_DIR'] = Join-Path $dir 'data'
    $info.EnvironmentVariables['WEBVIEW2_USER_DATA_FOLDER'] = Join-Path $dir 'webview'
    return $info
}

function Start-LauncherProcess($Config) {
    $portable = New-PortableTequilaStartInfo $Config
    if ($portable) {
        $child = [Diagnostics.Process]::Start($portable)
        $child.Dispose()
        return
    }
    $options = @{ FilePath = $Config.Launcher; WorkingDirectory = $Config.WorkingDirectory }
    if ($Config.Arguments) { $options.ArgumentList = $Config.Arguments }
    # The launcher is an interactive application intended to be visible in the stream.
    Start-Process @options -WindowStyle Normal
}

function Invoke-LaunchRequest($Config) {
    $game = Find-RunningApp $Config.Game
    if ($game) {
        Write-LaunchLog "Reuse game PID $($game.Id)."
        if (!$DryRun) { Show-LaunchWindow $game $Config }
        return
    }

    $launcher = Find-RunningApp $Config.Launcher
    $start = !$launcher -or $Config.Mode -eq 'commandLine'
    Write-LaunchLog "Launcher=$($Config.Launcher) mode=$($Config.Mode) startNew=$start"
    if ($DryRun) {
        if (!$start -and $Config.Mode -eq 'invokeButton') {
            $button = Find-PlayButton $launcher $Config
            Write-LaunchLog "Play button ready=$([bool]$button)."
        }
        return
    }
    if ($start) { Start-LauncherProcess $Config }
    $timer = [Diagnostics.Stopwatch]::StartNew()
    $shown = $false
    $pressed = $false
    while ($timer.Elapsed.TotalSeconds -lt $Config.Timeout) {
        $game = Find-RunningApp $Config.Game
        if ($game) {
            $pressed = $true
            if ($game.MainWindowHandle -ne [IntPtr]::Zero) {
                Show-LaunchWindow $game $Config
                Write-LaunchLog "Game window ready PID $($game.Id)."
                return
            }
        } elseif (!$pressed) {
            $launcher = Find-RunningApp $Config.Launcher
            if ($launcher -and (Get-LauncherHandle $launcher) -ne [IntPtr]::Zero) {
                if (!$shown) { Show-LaunchWindow $launcher; $shown = $true }
                if ($Config.Mode -eq 'focusOnly') {
                    Write-LaunchLog 'Launcher ready for manual Play.'
                    return
                }
                # Give the launcher's own automatic startup a head start before GUI fallback.
                if ($Config.Mode -eq 'invokeButton' -and (!$start -or $timer.Elapsed.TotalSeconds -ge 5)) {
                    try { $button = Find-PlayButton $launcher $Config }
                    catch { $button = $null }
                    if ($button -and !(Find-RunningApp $Config.Game)) {
                        $pressed = $true
                        $button.Invoke()
                        Write-LaunchLog 'Invoked launcher Play button once.'
                    }
                }
            }
        }
        Start-Sleep -Milliseconds 400
    }
    if ($game) { Write-LaunchLog "Game PID $($game.Id) is still starting." }
    else { Write-LaunchLog 'Game not detected. Use Play in the launcher or check its messages.' }
}

function Invoke-HomeLaunch {
    $mutex = [Threading.Mutex]::new($false, 'Local\VodkaHomeLaunch')
    $entered = $false
    try {
        try { $entered = $mutex.WaitOne(0) }
        catch [Threading.AbandonedMutexException] { $entered = $true }
        if (!$entered) { Write-LaunchLog 'Another launch is in progress.'; return }
        Invoke-LaunchRequest (Read-LaunchConfig $ConfigPath)
    } catch {
        Write-LaunchLog "Failed: $($_.Exception.Message)"
        throw
    } finally {
        if ($entered) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
    }
}

if ($MyInvocation.InvocationName -ne '.') { Invoke-HomeLaunch }
