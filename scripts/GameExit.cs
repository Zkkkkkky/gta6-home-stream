// Windows PowerShell 5.1. Only the GTA6 Sunshine command loads this helper.
using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;

namespace HomeStream {
    public interface IExitTarget {
        int Id { get; }
        string Image { get; }
        bool Running { get; }
        IntPtr MainWindow { get; }
        IntPtr Foreground { get; }
        bool OwnsVisibleWindow(IntPtr hwnd);
        bool Streaming();
        bool PostClose(IntPtr hwnd);
    }

    public sealed class ExitRequest {
        const uint F23 = 0x86, F24 = 0x87;
        readonly string expected;
        readonly int pid;
        readonly Func<IntPtr, bool> onGameDisplay;
        IntPtr armed;
        uint first, last;
        bool sent;

        public ExitRequest(int id, string game, string launcher) : this(id, game, launcher, null) {}

        public ExitRequest(int id, string game, string launcher, Func<IntPtr, bool> onGameDisplay) {
            pid = id;
            this.onGameDisplay = onGameDisplay;
            if (String.IsNullOrEmpty(game) || !Path.IsPathRooted(game)) return;
            string name = Path.GetFileName(game).ToLowerInvariant();
            if (name != "tequila.exe" && name != "vodka.exe" && name != "gta6.exe") return;
            if (String.Equals(game, launcher, StringComparison.OrdinalIgnoreCase)) return;
            expected = Path.GetFullPath(game);
        }

        public bool Matches(IExitTarget target) {
            return expected != null && pid > 0 && target.Id == pid && target.Running &&
                String.Equals(expected, target.Image, StringComparison.OrdinalIgnoreCase);
        }

        public void Reset() { armed = IntPtr.Zero; }

        internal bool AcceptsWindow(IExitTarget target, IntPtr hwnd) {
            if (hwnd == IntPtr.Zero || !target.OwnsVisibleWindow(hwnd)) return false;
            if (onGameDisplay == null) return hwnd == target.Foreground;
            // A window on the workstation screen is ineligible even when focused.
            // A disconnected or ambiguous display must never grant permission.
            try { return onGameDisplay(hwnd); }
            catch (Exception) { return false; }
        }

        public bool Receive(IExitTarget target, uint key, uint when, uint now) {
            IntPtr previous = armed;
            Reset(); // Each request consumes both keys, including failed attempts.
            if ((key != F23 && key != F24) || unchecked(now - when) > 500 ||
                (sent && unchecked(now - last) < 3000) || !Matches(target)) return false;
            IntPtr hwnd = target.MainWindow;
            if (!AcceptsWindow(target, hwnd) || !target.Streaming()) return false;
            if (key == F23) {
                first = when;
                armed = hwnd;
                return false;
            }
            if (previous != hwnd || unchecked(when - first) > 1000 || !Matches(target) ||
                hwnd != target.MainWindow || !AcceptsWindow(target, hwnd)) return false;
            sent = true;
            last = now;
            return target.PostClose(hwnd);
        }
    }

    public sealed class GameExit : IExitTarget {
        const uint WM_HOTKEY = 0x0312, WM_CLOSE = 0x0010, NoRepeat = 0x4000;
        const int FirstId = 0x4741, SecondId = 0x4742;
        readonly Process game;
        readonly string sunshine;
        readonly ExitRequest request;
        GameExit(Process tracked, string server, ExitRequest request) {
            game = tracked; sunshine = server; this.request = request;
        }

        [StructLayout(LayoutKind.Sequential)]
        struct Message {
            public IntPtr Window;
            public uint Type;
            public IntPtr Id, Data;
            public uint Time;
            public int X, Y;
            public uint Private;
        }
        [DllImport("user32.dll")] static extern bool RegisterHotKey(IntPtr h, int id, uint modifiers, uint vk);
        [DllImport("user32.dll")] static extern bool UnregisterHotKey(IntPtr h, int id);
        [DllImport("user32.dll")] static extern bool PeekMessageW(out Message msg, IntPtr h, uint min, uint max, uint op);
        [DllImport("user32.dll")] static extern uint MsgWaitForMultipleObjects(uint count, IntPtr[] handles, bool all, uint ms, uint mask);
        [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
        [DllImport("user32.dll")] static extern bool IsIconic(IntPtr h);
        [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
        [DllImport("user32.dll")] static extern bool IsWindowEnabled(IntPtr h);
        [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
        [DllImport("user32.dll")] static extern bool PostMessageW(IntPtr h, uint msg, IntPtr w, IntPtr l);
        [DllImport("iphlpapi.dll")] static extern uint GetExtendedUdpTable(
            [Out] byte[] bytes, ref int size, bool order, int family, int tableClass, int reserved);

        public int Id { get { return game.Id; } }
        public bool Running { get { return !game.HasExited; } }
        public string Image { get { game.Refresh(); return game.MainModule.FileName; } }
        public IntPtr MainWindow { get { return game.MainWindowHandle; } }
        public IntPtr Foreground { get { return GetForegroundWindow(); } }
        public bool OwnsVisibleWindow(IntPtr hwnd) {
            uint owner;
            return hwnd != IntPtr.Zero && IsWindowVisible(hwnd) && !IsIconic(hwnd) &&
                IsWindowEnabled(hwnd) && GetWindowThreadProcessId(hwnd, out owner) != 0 && owner == Id;
        }
        public bool PostClose(IntPtr hwnd) {
            return request.AcceptsWindow(this, hwnd) && Running && hwnd == MainWindow && OwnsVisibleWindow(hwnd) &&
                PostMessageW(hwnd, WM_CLOSE, IntPtr.Zero, IntPtr.Zero);
        }

        // The launcher watcher can outlive a stream. Require the dedicated Sunshine
        // executable to own all three IPv4 media sockets when processing either key.
        public bool Streaming() {
            int size = 0;
            if (GetExtendedUdpTable(null, ref size, false, 2, 1, 0) != 122 ||
                size < 4 || size > 16 * 1024 * 1024) return false;
            byte[] table = new byte[size];
            if (GetExtendedUdpTable(table, ref size, false, 2, 1, 0) != 0) return false;
            int server = MediaOwner(table);
            if (server == 0) return false;
            using (Process host = Process.GetProcessById(server)) {
                return host.SessionId == game.SessionId && !host.HasExited &&
                    String.Equals(host.MainModule.FileName, sunshine, StringComparison.OrdinalIgnoreCase);
            }
        }

        public static int MediaOwner(byte[] table) {
            if (table == null || table.Length < 4) return 0;
            int count = BitConverter.ToInt32(table, 0), server = 0, mask = 0;
            if (count < 3 || count > (table.Length - 4) / 12) return 0;
            for (int i = 0; i < count; ++i) {
                int offset = 4 + i * 12;
                int port = (table[offset + 4] << 8) | table[offset + 5];
                if (port < 47998 || port > 48000) continue;
                int owner = BitConverter.ToInt32(table, offset + 8);
                if (owner <= 0 || (server != 0 && owner != server)) return 0;
                server = owner;
                mask |= 1 << (port - 47998);
            }
            return mask == 7 ? server : 0;
        }

        public static void Wait(Process tracked, string expected, string launcher, string server) {
            Wait(tracked, expected, launcher, server, null);
        }

        public static void Wait(Process tracked, string expected, string launcher, string server,
                                Func<IntPtr, bool> onGameDisplay) {
            Wait(tracked, expected, launcher, server, onGameDisplay, null);
        }

        public static void Wait(Process tracked, string expected, string launcher, string server,
                                Func<IntPtr, bool> onGameDisplay, Func<bool> present) {
            var request = new ExitRequest(tracked.Id, expected, launcher, onGameDisplay);
            var target = new GameExit(tracked, server, request);
            if (!request.Matches(target)) return;
            IntPtr[] handles = { tracked.Handle };
            bool first = false, second = false;
            bool active = false, checkSession = true;
            var refresh = Stopwatch.StartNew();
            try {
                while (target.Running) {
                    if (present != null && !present()) return;
                    // Throttle display enumeration only for hotkey registration.
                    // Each key and the actual close still require fresh checks.
                    bool candidate = onGameDisplay != null || target.OwnsVisibleWindow(target.Foreground);
                    if (!candidate) checkSession = true;
                    if (candidate && (checkSession || refresh.ElapsedMilliseconds >= 2000)) {
                        active = target.Streaming() && (onGameDisplay == null ||
                            (request.Matches(target) && request.AcceptsWindow(target, target.MainWindow)));
                        checkSession = false;
                        refresh.Restart();
                    }
                    if (candidate && active && !first) {
                        first = RegisterHotKey(IntPtr.Zero, FirstId, NoRepeat, 0x86);
                        if (!first) return;
                        second = RegisterHotKey(IntPtr.Zero, SecondId, NoRepeat, 0x87);
                        if (!second) return;
                    } else if ((!candidate || !active) && first) {
                        request.Reset();
                        UnregisterHotKey(IntPtr.Zero, FirstId);
                        UnregisterHotKey(IntPtr.Zero, SecondId);
                        first = second = false;
                    }
                    Message msg;
                    while (PeekMessageW(out msg, new IntPtr(-1), WM_HOTKEY, WM_HOTKEY, 1)) {
                        uint key = (uint)((msg.Data.ToInt64() >> 16) & 0xffff);
                        if (!second || (msg.Data.ToInt64() & 15) != 0 ||
                            !((msg.Id.ToInt64() == FirstId && key == 0x86) ||
                              (msg.Id.ToInt64() == SecondId && key == 0x87))) {
                            request.Reset();
                            continue;
                        }
                        request.Receive(target, key, msg.Time, unchecked((uint)Environment.TickCount));
                    }
                    uint result = MsgWaitForMultipleObjects(1, handles, false, 250, 0x0080);
                    if (result == 0 || result == 0xffffffff) return;
                }
            } finally {
                if (first) UnregisterHotKey(IntPtr.Zero, FirstId);
                if (second) UnregisterHotKey(IntPtr.Zero, SecondId);
            }
        }
    }
}
