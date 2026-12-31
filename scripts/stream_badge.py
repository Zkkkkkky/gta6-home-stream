"""Per-Watch-Game passive overlay. No listener, service, traffic probes or saved state."""
import ctypes as ct
from ctypes import wintypes as wt
import os
from pathlib import Path
import queue
import re
import sys
import threading
import time

import display_identity
import display_target


PORTS = {47998, 47999, 48000}
LABELS = {"direct": "P2P 直连", "peer-relay": "Peer Relay 中继", "derp": "DERP 中继"}


def _table(tcp):
    """Read only IPv4 socket metadata. MIB_TCPROW_OWNER_PID / MIB_UDPROW_OWNER_PID."""
    api = ct.WinDLL("iphlpapi.dll", winmode=0x800)
    get = api.GetExtendedTcpTable if tcp else api.GetExtendedUdpTable
    width, kind = (6, 5) if tcp else (3, 1)
    n, buf = ct.c_uint32(), None
    for _ in range(4):
        rc = get(buf, ct.byref(n), False, 2, kind, 0)
        if rc == 122 and 4 <= n.value <= 32 * 1024 * 1024:
            buf = ct.create_string_buffer(n.value)
            continue
        if rc or buf is None:
            break
        count = ct.c_uint32.from_buffer(buf).value
        if 4 + count * width * 4 > ct.sizeof(buf):
            break
        return ((ct.c_uint32 * width) * count).from_buffer(buf, 4)
    raise OSError


def _port(raw):
    return (raw & 255) * 256 + ((raw >> 8) & 255)


def _address(raw):
    return ".".join(map(str, raw.to_bytes(4, "little")))


def _tcp():
    listeners, sessions = {47984: set(), 48010: set()}, {}
    for state, ip, port, remote, source, pid in _table(True):
        service = _port(port)
        if state == 2 and service in listeners:
            listeners[service].add(pid)
        elif service == 48010 and remote and 5 <= state <= 11:
            # TIME_WAIT may have PID 0. Only count tuples newly observed during
            # this watch, with a verified Sunshine listener still owning the port.
            sessions[(_address(ip), _address(remote), _port(source))] = (pid, state)
    owners = listeners[47984] & listeners[48010]
    if len(owners) != 1 or any(len(group) != 1 for group in listeners.values()):
        raise OSError
    return owners.pop(), sessions


def _media_open(pid, local):
    return PORTS <= {_port(port) for address, port, owner in _table(False)
                     if owner == pid and (not address or _address(address) == local)}


class _Session:
    """Correlate a fresh Sunshine connection event with this RTSP exchange only."""
    def __init__(self, pid, initial):
        self.pid = pid
        self.seen = set(initial)
        self.recent = {}
        self.route = None
        self.serial = 0
        self.multiple = False

    def update(self, now, rows, events):
        self.recent = {key: at for key, at in self.recent.items() if now - at <= 10}
        fresh = {}
        for key, (owner, state) in rows.items():
            if key not in self.seen and (owner == self.pid or (state == 11 and owner == 0)):
                fresh[key] = now
        self.recent.update(fresh)
        self.seen = set(rows)
        if self.route and any(key[:2] != self.route for key in self.recent):
            self.route = None
        for index, event in enumerate(events):
            self.serial += 1
            if event in ("stop", "multiple"):
                self.route = None
                self.recent.clear()
                self.multiple = event == "multiple"
                # A quick reconnect can put both log events in one read. Retain
                # only sockets first seen now, never the last session's tuples.
                if event == "stop" and events[index + 1:] == ["start", "connected"]:
                    self.recent.update(fresh)
            elif event == "start":
                self.multiple = False
                self.route = None
            elif event == "connected":
                routes = {key[:2] for key in self.recent}
                # RTSP uses a new TCP connection per request. A single SYN or
                # availability check is not sufficient evidence of a handshake.
                if self.route or self.multiple or len(routes) != 1 or len(self.recent) < 2:
                    self.route = None
                else:
                    self.route = routes.pop()
                self.recent.clear()
        if self.route and not _media_open(self.pid, self.route[0]):
            self.route = None
        return self.route


class _Log:
    """Only consume log lines appended since the launcher captured the byte offset."""
    def __init__(self, path, offset):
        self.path, self.offset = path, offset
        self.identity = path.stat().st_ino
        self.partial = b""

    def events(self):
        info = self.path.stat()
        if info.st_ino != self.identity or not 0 <= info.st_size - self.offset <= 512 * 1024:
            raise OSError
        if info.st_size == self.offset:
            return []
        with self.path.open("rb") as stream:
            stream.seek(self.offset)
            chunk = stream.read(info.st_size - self.offset)
        self.offset += len(chunk)
        lines = (self.partial + chunk).split(b"\n")
        self.partial = lines.pop()[-256:]
        events = []
        for line in lines:
            match = re.fullmatch(rb"\[\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+]: Info: (.+)", line.rstrip())
            if not match:
                continue
            message = match[1]
            if message == b"CLIENT CONNECTED":
                events.append("connected")
            elif message in (b"CLIENT DISCONNECTED", b"Process terminated") or message.endswith(b": Ping Timeout"):
                events.append("stop")
            elif message.startswith(b"New streaming session started [active sessions: "):
                events.append("start" if message.endswith(b": 1]") else "multiple")
        return events


class _Processes:
    def __init__(self, owner, pid, exe):
        self.kernel = k = ct.WinDLL("kernel32.dll")
        k.OpenProcess.restype = wt.HANDLE
        self.owner = wt.HANDLE(k.OpenProcess(0x100000, False, owner))  # SYNCHRONIZE
        self.server = wt.HANDLE(k.OpenProcess(0x101000, False, pid))
        buf, length = ct.create_unicode_buffer(32768), wt.DWORD(32768)
        if (not self.owner or not self.server
                or not k.QueryFullProcessImageNameW(self.server, 0, buf, ct.byref(length))
                or Path(buf.value) != exe):
            raise OSError

    def alive(self, wait_ms):
        return (self.kernel.WaitForSingleObject(self.owner, wait_ms) == 258
                and self.kernel.WaitForSingleObject(self.server, 0) == 258)


class _Badge:
    """A native, translucent click-through utility window. Never activate or focus."""
    def __init__(self, monitor_device_path=None):
        self.u = u = ct.WinDLL("user32.dll")
        self.g = g = ct.WinDLL("gdi32.dll")
        self.monitor_device_path = monitor_device_path
        if monitor_device_path is None:
            u.SetProcessDPIAware()
        else:
            # This helper owns its UI thread. Use the same physical pixels as
            # the monitor enumeration even when the desktop scales differ.
            u.SetThreadDpiAwarenessContext.argtypes = (wt.HANDLE,)
            u.SetThreadDpiAwarenessContext.restype = wt.HANDLE
            if not u.SetThreadDpiAwarenessContext(-4):
                raise OSError("Cannot verify badge coordinates")
        u.CreateWindowExW.restype = wt.HWND
        g.CreateFontW.restype = wt.HANDLE
        g.CreateRoundRectRgn.restype = wt.HANDLE
        self.hwnd = self.font = self.state = None

    def hide(self):
        if self.hwnd:
            self.u.DestroyWindow(self.hwnd)
            self.g.DeleteObject(self.font)
            self.hwnd = self.font = self.state = None

    def show(self, kind):
        u, g = self.u, self.g
        if self.monitor_device_path is None:
            left = top = 0
            w, h = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
        else:
            screen = display_identity.find_virtual_display(self.monitor_device_path)
            if not screen:
                self.hide()
                return
            left, top = screen["x"], screen["y"]
            w, h = screen["width"], screen["height"]
        if self.state == (kind, left, top, w, h):
            return
        self.hide()
        if kind not in LABELS or w < 640 or h < 360:
            return
        size = max(15, round(24 * min(w / 1920, h / 1080)))
        width, height = size * (10 if kind == "peer-relay" else 7), size * 2
        x, y = left + w - width - size, top + h - height - size
        # NOACTIVATE | LAYERED | TOOLWINDOW | TRANSPARENT | TOPMOST.
        # WS_POPUP | SS_CENTER | SS_CENTERIMAGE | SS_NOPREFIX. Created hidden.
        ex = 0x08000000 | 0x80000 | 0x80 | 0x20 | 0x08
        self.hwnd = wt.HWND(u.CreateWindowExW(ex, "STATIC", LABELS[kind], 0x80000281,
                                              x, y, width, height, None, None, None, None))
        if not self.hwnd or not u.SetLayeredWindowAttributes(self.hwnd, 0, 195, 2):
            raise OSError
        self.font = wt.HANDLE(g.CreateFontW(-size, 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, 4, 0,
                                           "Microsoft YaHei UI"))
        u.SendMessageW(self.hwnd, 0x30, self.font, 1)  # WM_SETFONT
        region = wt.HANDLE(g.CreateRoundRectRgn(0, 0, width, height, size, size))
        if region and not u.SetWindowRgn(self.hwnd, region, True):
            g.DeleteObject(region)
        # Avoid inheriting a hidden first ShowWindow from the launcher.
        if not u.SetWindowPos(self.hwnd, wt.HWND(-1), x, y, width, height, 0x10 | 0x40):
            raise OSError  # SWP_NOACTIVATE | SWP_SHOWWINDOW
        self.state = kind, left, top, w, h

    def pump(self):
        message = wt.MSG()
        while self.u.PeekMessageW(ct.byref(message), None, 0, 0, 1):
            self.u.DispatchMessageW(ct.byref(message))


class _Sampling:
    """One queue per connection; a late result cannot revive a disconnected badge."""
    def __init__(self, route):
        self.route = route
        self.kind = None
        self.deadline = self.next_read = self.refresh = 0
        self.status = self.monitor = None
        self.results = queue.SimpleQueue()
        self.busy = False

    def _read(self):
        # Delay these imports until after observing RTSP. Never run them on a LAN session.
        try:
            from remote_dialog import _read_status
            from remote_path import PathMonitor

            if self.monitor is None:
                self.monitor = PathMonitor()
            if time.monotonic() >= self.refresh:
                self.status = _read_status()
                self.refresh = time.monotonic() + 20
            if not self.status.enabled or (self.status.computer, self.status.phone) != self.route:
                self.results.put((None, 20))
                return
            sample = self.monitor.sample(self.status)
            self.results.put((sample.kind if sample.kind in LABELS else None, sample.interval))
        except Exception:
            self.results.put((None, 15))

    def poll(self, now):
        if self.busy:
            try:
                self.kind, delay = self.results.get_nowait()
            except queue.Empty:
                pass
            else:
                self.busy = False
                self.deadline = now + 6
                self.next_read = now + delay
        if not self.busy and now >= self.next_read:
            self.busy = True
            threading.Thread(target=self._read, daemon=True).start()
        return self.kind if now < self.deadline else None


def _tailnet(route):
    return route and all(ip.startswith("100.") and 64 <= int(ip.split(".")[1]) <= 127 for ip in route)


def _log_path(home, filename):
    if filename == "sunshine.log":
        return home / "config" / filename
    if re.fullmatch(r"sunshine-[0-9]{8}-[0-9]{6}-[0-9]{3}\.log", filename):
        return home / "config/logs" / filename
    raise ValueError("Unexpected host log filename")


def watch(owner, offset, filename="sunshine.log"):
    pid, initial = _tcp()
    home = Path(os.environ["LOCALAPPDATA"]) / "GTA6Home/Sunshine"
    # Pin the stream's target. A missing or ambiguous monitor during play
    # must never move the overlay to the physical desktop.
    try:
        target = display_target.read(home / "config")
    except (OSError, RuntimeError):
        return
    processes = _Processes(owner, pid, home / "sunshine.exe")
    log = _Log(_log_path(home, filename), offset)
    session = _Session(pid, initial)
    badge = sampling = None
    start = next_tcp = time.monotonic()
    try:
        while processes.alive(100 if badge else 180):
            if badge:
                badge.pump()
            now = time.monotonic()
            try:
                events = log.events()
            except OSError:
                # Rotation, truncation or a large gap loses session attribution.
                # Hide immediately and start at EOF for future handshakes only.
                if badge:
                    badge.hide()
                    badge = None
                sampling = None
                log = _Log(log.path, log.path.stat().st_size)
                current_pid, rows = _tcp()
                if current_pid != pid:
                    return
                session = _Session(pid, rows)
                continue
            if events or now >= next_tcp:
                current_pid, rows = _tcp()
                if current_pid != pid:
                    return
                serial = session.serial
                route = session.update(now, rows, events)
                if not _tailnet(route):
                    sampling = None
                elif sampling is None or serial != session.serial:
                    sampling = _Sampling(route)
                next_tcp = now + (0.5 if sampling else 0.2 if now - start < 12 else 3)
            kind = sampling.poll(now) if sampling else None
            if kind:
                if badge is None:
                    badge = _Badge(target["monitor_device_path"] if target else None)
                badge.show(kind)
            elif badge:
                badge.hide()
                badge = None
    finally:
        if badge:
            badge.hide()


if __name__ == "__main__" and os.environ.get("SUNSHINE_APP_NAME") == "GTA6":
    try:
        if len(sys.argv) in (3, 4) and int(sys.argv[1]) == os.getppid():
            watch(os.getppid(), int(sys.argv[2]), *sys.argv[3:])
    except (OSError, ValueError, KeyError):
        pass  # Never interfere with the game on unavailable or ambiguous evidence.
