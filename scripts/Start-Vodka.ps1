# Windows PowerShell 5.1. Run as a detached Sunshine command in the user's session.
[CmdletBinding()]
param(
    [string]$ConfigPath,
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'Check-GameDisplay.ps1')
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
        [StructLayout(LayoutKind.Sequential)] struct Rect { public int Left, Top, Right, Bottom; }
        [StructLayout(LayoutKind.Sequential)] struct Point { public int X, Y; }
        [StructLayout(LayoutKind.Sequential)] struct Monitor {
            public int Size;
            public Rect Display, Work;
            public int Flags;
        }
        [DllImport("user32.dll")] static extern bool GetClientRect(IntPtr h, out Rect r);
        [DllImport("user32.dll")] static extern bool ClientToScreen(IntPtr h, ref Point p);
        [DllImport("user32.dll")] static extern IntPtr MonitorFromWindow(IntPtr h, uint flags);
        [DllImport("user32.dll")] static extern bool GetMonitorInfo(IntPtr m, ref Monitor info);
        [DllImport("user32.dll")] static extern IntPtr GetShellWindow();
        [DllImport("user32.dll", CharSet=CharSet.Unicode)]
        static extern int GetClassName(IntPtr h, System.Text.StringBuilder name, int length);
        public static bool IsDesktop(IntPtr h) {
            IntPtr shell = GetShellWindow();
            if (h == IntPtr.Zero || shell == IntPtr.Zero || Owner(h) != Owner(shell)) return false;
            var name = new System.Text.StringBuilder(80);
            if (GetClassName(h, name, name.Capacity) == 0) return false;
            string n = name.ToString();
            return n == "Progman" || n == "WorkerW" || n == "Shell_TrayWnd" || n == "Shell_SecondaryTrayWnd";
        }
        public static bool CoversMonitor(IntPtr h) {
            var info = new Monitor { Size = Marshal.SizeOf(typeof(Monitor)) };
            var origin = new Point();
            Rect r;
            IntPtr m = MonitorFromWindow(h, 0);
            if (m == IntPtr.Zero || !GetMonitorInfo(m, ref info) ||
                !GetClientRect(h, out r) || !ClientToScreen(h, ref origin)) return false;
            // Check client pixels against the entire monitor, not its taskbar-excluding work area.
            return Math.Abs(origin.X - info.Display.Left) <= 2 && Math.Abs(origin.Y - info.Display.Top) <= 2 &&
                Math.Abs(origin.X + r.Right - info.Display.Right) <= 2 &&
                Math.Abs(origin.Y + r.Bottom - info.Display.Bottom) <= 2;
        }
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

function Confirm-TequilaPresentation($App, $Config) {
    # Tequila creates its HWND before applying borderless mode. SetForegroundWindow
    # can succeed on that first window while the launcher takes focus a moment later.
    if ([IO.Path]::GetFileName($Config.Launcher) -ne 'tequila-launcher.exe' -or
        [IO.Path]::GetFileName($Config.Game) -ne 'tequila.exe' -or
        ![IO.Path]::IsPathRooted($Config.Game) -or $App.Path -ne $Config.Game) { return }
    $api = Get-WindowApi
    $stable = 0
    $attempts = 0
    $previous = [IntPtr]::Zero
    for ($i = 0; $i -lt 24; $i++) {
        Start-Sleep -Milliseconds 250
        $App.Refresh()
        if ($App.HasExited) { return }
        $window = $App.MainWindowHandle
        if ($window -ne $previous) { $stable = 0; $previous = $window }
        if ($window -eq [IntPtr]::Zero -or $api::Owner($window) -ne $App.Id -or
            !$api::IsWindowVisible($window) -or $api::IsIconic($window)) { $stable = 0; continue }
        $front = $api::GetForegroundWindow()
        if ($front -eq [IntPtr]::Zero) { $stable = 0; continue }
        $full = $api::CoversMonitor($window)
        if ($front -eq $window) {
            if ($full) { $stable++ } else { $stable = 0 }
            if ($stable -ge 4 -and $i -ge 5) {
                Write-LaunchLog "Verified full-screen client and foreground PID $($App.Id), retries=$attempts."
                return
            }
            continue
        }
        $stable = 0
        # Leave unrelated foreground applications and game dialogs alone.
        $menu = Find-RunningApp $Config.Launcher
        $ownMenu = $menu -and $api::Owner($front) -eq $menu.Id -and
            ($api::IsIconic($front) -or (Get-LauncherHandle $menu) -eq $front)
        if (!$ownMenu -and !$api::IsDesktop($front)) {
            Write-LaunchLog "Another window has focus. Leaving it in place; fullscreen=$full."
            return
        }
        if (!$full -or $i -lt 2 -or $attempts -ge 2 -or ($attempts -eq 1 -and $i -lt 8)) { continue }
        if ($App.HasExited -or $api::Owner($window) -ne $App.Id -or
            $api::GetForegroundWindow() -ne $front -or $api::IsIconic($window)) { return }
        $attempts++
        [void]$api::SetForegroundWindow($window)
        if ($ownMenu -and $api::GetForegroundWindow() -eq $front) {
            if (!(Hide-CoveringLauncher $api $App $window $Config)) {
                [void](Restore-GameFocus $api $App $window $Config)
            }
        }
    }
    Write-LaunchLog "Full-screen foreground not confirmed for PID $($App.Id); fullscreen=$full retries=$attempts."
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

function Set-StreamGameWindow($App, $Config, $Screen) {
    if (!$Screen) {
        Show-LaunchWindow $App $Config
        Confirm-TequilaPresentation $App $Config
        return
    }
    if (![IO.Path]::IsPathRooted($Config.Game) -or $App.Path -ne $Config.Game) {
        throw 'Dedicated placement requires the configured game executable path.'
    }
    # Move as soon as the real HWND is available. The game may re-create or
    # resize it during its first borderless transition. Never activate it here.
    $stable=0
    $previous=[IntPtr]::Zero
    for ($sample=0; $sample -lt 40; $sample++) {
        $App.Refresh()
        if ($App.HasExited) { return }
        $handle=$App.MainWindowHandle
        $current=[HomeStream.GameDisplay]::Resolve($Screen.Path)
        if ($current.Name -ne $Screen.Name) { throw 'Dedicated screen changed during startup' }
        if ($handle -ne $previous) { $stable=0; $previous=$handle }
        if ($handle -ne [IntPtr]::Zero -and (Get-WindowApi)::Owner($handle) -eq $App.Id) {
            if ($current.Covers($handle)) {
                $stable++
                if ($stable -ge 6 -and $sample -ge 12) {
                    Write-LaunchLog "Verified dedicated full-screen PID $($App.Id) on $($current.Name) $($current.Width)x$($current.Height) origin $($current.X),$($current.Y)."
                    return
                }
            } else {
                $stable=0
                if ($sample % 2 -eq 0) { [void]$current.Place($handle,$App.Id,$true) }
            }
        } else { $stable=0 }
        Start-Sleep -Milliseconds 200
    }
    throw 'Game did not cover the dedicated screen. Check borderless fullscreen.'
}

function Invoke-LaunchRequest($Config) {
    $screen = if (!$DryRun -and $env:SUNSHINE_APP_NAME -eq 'GTA6') { Get-GameDisplay }
    if ($screen -and ![IO.Path]::IsPathRooted($Config.Game)) {
        throw 'Configure an absolute game path for the dedicated screen.'
    }
    $game = Find-RunningApp $Config.Game
    if ($game) {
        Write-LaunchLog "Reuse game PID $($game.Id)."
        if (!$DryRun) {
            Set-StreamGameWindow $game $Config $screen
        }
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
                Write-LaunchLog "Game window ready PID $($game.Id)."
                Set-StreamGameWindow $game $Config $screen
                return
            }
        } elseif (!$pressed) {
            $launcher = Find-RunningApp $Config.Launcher
            if ($launcher -and (Get-LauncherHandle $launcher) -ne [IntPtr]::Zero) {
                if (!$shown) {
                    if (!$screen) { Show-LaunchWindow $launcher }
                    elseif ($Config.Mode -eq 'focusOnly' -or $start -or (Get-WindowApi)::IsIconic((Get-LauncherHandle $launcher))) {
                        [void]$screen.Place((Get-LauncherHandle $launcher), $launcher.Id, $false)
                    }
                    $shown = $true
                }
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
