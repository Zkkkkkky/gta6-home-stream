# Synthetic keys and processes. The only WM_CLOSE goes to our private, message-only HWND.
param([switch]$MockOnly)
$ErrorActionPreference = 'Stop'
$base = Split-Path $PSScriptRoot -Parent
$source = [IO.File]::ReadAllText((Join-Path $base 'scripts\GameExit.cs'))
$mock = @'
public sealed class MockExitTarget : HomeStream.IExitTarget {
    public int Id { get; set; }
    public string Image { get; set; }
    public bool Running { get; set; }
    public IntPtr MainWindow { get; set; }
    public IntPtr Foreground { get; set; }
    public bool VisibleAndOwned { get; set; }
    public bool Connected { get; set; }
    public bool SwitchDuringCheck { get; set; }
    public IntPtr ScreenWindow { get; set; }
    public bool LoseDisplayDuringCheck { get; set; }
    public bool DisplayError { get; set; }
    public Func<IntPtr, bool> DisplayGuard() {
        return delegate(IntPtr hwnd) {
            if (DisplayError) throw new InvalidOperationException("display unavailable");
            return hwnd == ScreenWindow;
        };
    }
    public int Requests;
    public IntPtr Last;
    public Func<IntPtr, bool> Delivery;
    public bool OwnsVisibleWindow(IntPtr hwnd) {
        return VisibleAndOwned && hwnd == MainWindow;
    }
    public bool Streaming() {
        if (SwitchDuringCheck) Foreground = new IntPtr(42);
        if (LoseDisplayDuringCheck) ScreenWindow = IntPtr.Zero;
        return Connected;
    }
    public bool PostClose(IntPtr hwnd) {
        Requests++;
        Last = hwnd;
        return Delivery == null || Delivery(hwnd);
    }
}

public static class GameExitWindowCheck {
    [StructLayout(LayoutKind.Sequential)]
    struct Msg {
        public IntPtr Window;
        public uint Type;
        public IntPtr Id, Data;
        public uint Time;
        public int X, Y;
        public uint Private;
    }
    [DllImport("user32.dll", CharSet=CharSet.Unicode)]
    static extern IntPtr CreateWindowExW(uint ex, string cls, string caption, uint style, int x, int y,
        int width, int height, IntPtr parent, IntPtr menu, IntPtr instance, IntPtr data);
    [DllImport("user32.dll")] static extern bool DestroyWindow(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr hwnd);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint process);
    [DllImport("user32.dll")] static extern bool PeekMessageW(out Msg msg, IntPtr hwnd, uint min, uint max, uint flags);
    [DllImport("user32.dll")] public static extern uint MapVirtualKeyW(uint code, uint map);

    public static bool Verify() {
        // HWND_MESSAGE prevents a visible, interactive or foreground window.
        IntPtr sink = CreateWindowExW(0, "STATIC", "", 0, 0, 0, 0, 0, new IntPtr(-3),
                                      IntPtr.Zero, IntPtr.Zero, IntPtr.Zero);
        if (sink == IntPtr.Zero) throw new Exception("Could not create isolated test sink");
        try {
            var impl = typeof(HomeStream.GameExit);
            var flags = System.Reflection.BindingFlags.Static | System.Reflection.BindingFlags.NonPublic;
            var post = impl.GetMethod("PostMessageW", flags);
            uint close = (uint)impl.GetField("WM_CLOSE", flags).GetRawConstantValue();
            int self = Process.GetCurrentProcess().Id;
            var target = new MockExitTarget {
                Id = self, Image = @"C:\isolated-test\tequila.exe", Running = true, Connected = true,
                VisibleAndOwned = true, MainWindow = sink, Foreground = sink,
                Delivery = delegate(IntPtr handle) {
                    uint owner;
                    if (handle != sink || close != 0x10 || IsWindowVisible(sink) ||
                        GetWindowThreadProcessId(sink, out owner) == 0 || owner != self)
                        throw new Exception("Test window identity changed");
                    return (bool)post.Invoke(null, new object[] { sink, close, IntPtr.Zero, IntPtr.Zero });
                }
            };
            var request = new HomeStream.ExitRequest(self, target.Image, @"C:\isolated-test\launcher.exe");
            if (request.Receive(target, 0x86, 100, 100) || !request.Receive(target, 0x87, 200, 200))
                return false;
            Msg received;
            return PeekMessageW(out received, sink, close, close, 1) && received.Type == close &&
                received.Window == sink && received.Id == IntPtr.Zero && received.Data == IntPtr.Zero &&
                !PeekMessageW(out received, sink, close, close, 1);
        } finally {
            DestroyWindow(sink);
        }
    }
}
'@
Add-Type -TypeDefinition ($source + [Environment]::NewLine + $mock)
$script:checks = 0
$gamePath = 'C:\mock-game\tequila.exe'
$launcherPath = 'C:\mock-game\tequila-launcher.exe'

function Assert-ExitCheck([bool]$Condition, [string]$Description) {
    if (!$Condition) { throw "Failed: $Description" }
    $script:checks++
}
function New-MockExitState {
    $script:target = [MockExitTarget]::new()
    $target.Id = 1234
    $target.Image = $gamePath
    $target.Running = $true
    $target.MainWindow = [IntPtr]321
    $target.Foreground = $target.MainWindow
    $target.VisibleAndOwned = $true
    $target.Connected = $true
    $script:request = [HomeStream.ExitRequest]::new(1234, $gamePath, $launcherPath)
}

New-MockExitState
Assert-ExitCheck (!$request.Receive($target, 0x87, 980, 980)) 'F24 alone does nothing'
Assert-ExitCheck (!$request.Receive($target, 0x86, 1000, 1010)) 'F23 alone does nothing'
Assert-ExitCheck ($request.Receive($target, 0x87, 1100, 1110)) 'valid confirmed sequence'
Assert-ExitCheck ($target.Requests -eq 1 -and $target.Last -eq $target.MainWindow) 'only tracked main window'
Assert-ExitCheck (!$request.Receive($target, 0x87, 1120, 1120)) 'no repeated closure'
[void]$request.Receive($target, 0x86, 1300, 1300)
Assert-ExitCheck (!$request.Receive($target, 0x87, 1400, 1400)) 'defer to game confirmation'
Assert-ExitCheck ($target.Requests -eq 1 -and $target.Running) 'request does not end the process'

foreach ($change in @(
    { $target.Foreground = [IntPtr]1 },
    { $target.MainWindow = [IntPtr]11; $target.Foreground = [IntPtr]11 },
    { $target.MainWindow = [IntPtr]::Zero; $target.Foreground = [IntPtr]::Zero },
    { $target.Image = 'D:\other\tequila.exe' },
    { $target.Id = 555 },
    { $target.Running = $false },
    { $target.VisibleAndOwned = $false },
    { $target.Connected = $false },
    { $target.SwitchDuringCheck = $true },
    { $request.Reset() },
    { [void]$request.Receive($target, 0x81, 1050, 1050) }
)) {
    New-MockExitState
    [void]$request.Receive($target, 0x86, 1000, 1000)
    & $change
    [void]$request.Receive($target, 0x87, 1100, 1100)
    Assert-ExitCheck ($target.Requests -eq 0) "state changed: $change"
}
New-MockExitState
[void]$request.Receive($target, 0x86, 1000, 1000)
[void]$request.Receive($target, 0x87, 2001, 2001)
[void]$request.Receive($target, 0x86, 3000, 3000)
[void]$request.Receive($target, 0x87, 3100, 3700)
Assert-ExitCheck ($target.Requests -eq 0) 'timeout or stale queued event'
foreach ($invalid in @('tequila.exe', 'C:\mock-game\editor.exe', $launcherPath)) {
    $target.Image = $invalid
    $request = [HomeStream.ExitRequest]::new(1234, $invalid, $launcherPath)
    Assert-ExitCheck (!$request.Matches($target)) "untrusted target: $invalid"
}
New-MockExitState
$request = [HomeStream.ExitRequest]::new(1234, $gamePath, $gamePath)
Assert-ExitCheck (!$request.Matches($target)) 'launcher is never closed'

function New-MockDisplayExit {
    New-MockExitState
    $target.ScreenWindow = $target.MainWindow
    $target.Foreground = [IntPtr]42
    $script:request = [HomeStream.ExitRequest]::new(1234, $gamePath, $launcherPath, $target.DisplayGuard())
}

New-MockDisplayExit
Assert-ExitCheck (!$request.Receive($target, 0x86, 1000, 1000)) 'first key only arms background exit'
$target.Foreground = [IntPtr]77
Assert-ExitCheck ($request.Receive($target, 0x87, 1100, 1100)) 'verified display allows background exit'
Assert-ExitCheck ($target.Requests -eq 1 -and $target.Last -eq $target.MainWindow -and
    $target.Foreground -eq [IntPtr]77) 'only the game receives exit without switching desktop focus'

foreach ($change in @(
    { $target.ScreenWindow = [IntPtr]42; $target.Foreground = $target.MainWindow },
    { $target.LoseDisplayDuringCheck = $true },
    { $target.DisplayError = $true; $target.Foreground = $target.MainWindow },
    { $target.MainWindow = [IntPtr]11; $target.ScreenWindow = $target.MainWindow },
    { $target.VisibleAndOwned = $false },
    { $target.Id++ },
    { $target.Image = $launcherPath },
    { $target.Running = $false },
    { $target.Connected = $false }
)) {
    New-MockDisplayExit
    [void]$request.Receive($target, 0x86, 1000, 1000)
    & $change
    [void]$request.Receive($target, 0x87, 1100, 1100)
    Assert-ExitCheck ($target.Requests -eq 0) "background exit state changed: $change"
}
New-MockDisplayExit
$target.Foreground = $target.MainWindow
$target.ScreenWindow = [IntPtr]::Zero
[void]$request.Receive($target, 0x86, 1000, 1000)
$target.ScreenWindow = $target.MainWindow
[void]$request.Receive($target, 0x87, 1100, 1100)
Assert-ExitCheck ($target.Requests -eq 0) 'wrong screen cannot arm even in foreground'
New-MockDisplayExit
$target.DisplayError = $true
[void]$request.Receive($target, 0x86, 1000, 1000)
$target.DisplayError = $false
[void]$request.Receive($target, 0x87, 1100, 1100)
Assert-ExitCheck ($target.Requests -eq 0) 'throwing display guard cannot arm'

# MIB_UDPTABLE_OWNER_PID fixture. IPv4 port fields use network byte order.
$rows = [byte[]]::new(40)
$rows[0] = 3
foreach ($index in 0..2) {
    $port = 47998 + $index
    $rows[8 + 12 * $index] = $port -shr 8
    $rows[9 + 12 * $index] = $port -band 255
    $rows[12 + 12 * $index] = 57
}
Assert-ExitCheck ([HomeStream.GameExit]::MediaOwner($rows) -eq 57) 'one active media owner'
$rows[36] = 58
Assert-ExitCheck ([HomeStream.GameExit]::MediaOwner($rows) -eq 0) 'conflicting owners'
$rows[36] = 57
$rows[33] = 12
Assert-ExitCheck ([HomeStream.GameExit]::MediaOwner($rows) -eq 0) 'missing media port'
$rows[0] = 4
Assert-ExitCheck ([HomeStream.GameExit]::MediaOwner($rows) -eq 0) 'truncated table'

# Extract just the watcher function so no launcher configuration is opened.
$tokens = $errors = $null
$watch = [Management.Automation.Language.Parser]::ParseFile(
    (Join-Path $base 'scripts\Watch-Game.ps1'), [ref]$tokens, [ref]$errors)
Assert-ExitCheck (!$errors) 'watcher parses'
$wait = $watch.Find({param($node)
    $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Wait-TrackedGame'
}, $false)
. ([scriptblock]::Create($wait.Extent.Text))
$fake = [pscustomobject]@{ Waited = 0 }
$fake | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { $this.Waited++ }
$script:fromSunshine = $false
Wait-TrackedGame $fake ([pscustomobject]@{ Game = $gamePath; Launcher = $launcherPath })
$script:fromSunshine = $true
Wait-TrackedGame $fake ([pscustomobject]@{ Game = 'tequila.exe'; Launcher = $launcherPath })
Assert-ExitCheck ($fake.Waited -eq 2) 'ordinary waiting remains available without hotkeys'
if (!$MockOnly) {
    Assert-ExitCheck ([GameExitWindowCheck]::Verify()) 'exactly one real WM_CLOSE delivered to message-only test sink'
    foreach ($vk in 0x86, 0x87) {
        $scan = [GameExitWindowCheck]::MapVirtualKeyW($vk, 0)
        Assert-ExitCheck ($scan -ne 0 -and [GameExitWindowCheck]::MapVirtualKeyW($scan, 1) -eq $vk) "scan code for $vk"
    }
}
Write-Host "Game exit isolated checks passed: $checks"
