"""Match an active extended desktop to its Windows monitor interface path."""
import ctypes as ct
from ctypes import wintypes as wt
from functools import cache
from itertools import count


class _Device(ct.Structure):
    _fields_ = [("size", wt.DWORD), ("name", wt.WCHAR * 32), ("label", wt.WCHAR * 128),
                ("flags", wt.DWORD), ("id", wt.WCHAR * 128), ("key", wt.WCHAR * 128)]


class _Monitor(ct.Structure):
    _fields_ = [("size", wt.DWORD), ("bounds", wt.RECT), ("work", wt.RECT),
                ("flags", wt.DWORD), ("name", wt.WCHAR * 32)]


def _devices(user, parent=None):
    # EDD_GET_DEVICE_INTERFACE_NAME (1) requests the child monitor's interface
    # path. The adapter itself needs the hardware identifier returned with 0.
    for index in count():
        item = _Device(size=ct.sizeof(_Device))
        if not user.EnumDisplayDevicesW(parent, index, ct.byref(item), int(parent is not None)):
            break
        if item.flags & 1:  # DISPLAY_DEVICE_ATTACHED_TO_DESKTOP / DISPLAY_DEVICE_ACTIVE
            yield item


@cache
def _display_api():
    # Keep the DLL and signatures, never the monitor list. A running overlay
    # checks for device changes on every pass through its message loop.
    user = ct.WinDLL("user32.dll", winmode=0x800)
    proc = ct.WINFUNCTYPE(wt.BOOL, wt.HANDLE, wt.HDC, ct.POINTER(wt.RECT), wt.LPARAM)
    user.EnumDisplayMonitors.argtypes = (wt.HDC, ct.POINTER(wt.RECT), proc, wt.LPARAM)
    user.GetMonitorInfoW.argtypes = (wt.HANDLE, ct.POINTER(_Monitor))
    user.EnumDisplayDevicesW.argtypes = (wt.LPCWSTR, wt.DWORD, ct.POINTER(_Device), wt.DWORD)
    user.SetThreadDpiAwarenessContext.argtypes = (wt.HANDLE,)
    user.SetThreadDpiAwarenessContext.restype = wt.HANDLE
    return user, proc


def enumerate_displays():
    """Return one row per active monitor, in physical desktop coordinates."""
    user, proc = _display_api()
    monitors = {}

    @proc
    def visit(handle, dc, clip, data):
        info = _Monitor(size=ct.sizeof(_Monitor))
        if not user.GetMonitorInfoW(handle, ct.byref(info)) or not info.name:
            return False
        name = info.name.casefold()
        if name in monitors:
            return False
        monitors[name] = info
        return True

    old = user.SetThreadDpiAwarenessContext(-4)  # PER_MONITOR_AWARE_V2
    if not old:
        raise OSError("Cannot verify physical desktop coordinates")
    try:
        if not user.EnumDisplayMonitors(None, None, visit, 0):
            raise OSError("Display enumeration failed")
        rows = []
        for adapter in _devices(user):
            info = monitors.get(adapter.name.casefold())
            if info is None:
                continue
            r = info.bounds
            for child in _devices(user, adapter.name):
                rows.append(dict(name=adapter.name, path=child.id, adapter=adapter.label,
                                 hardware=adapter.id, primary=bool(info.flags & 1),
                                 x=r.left, y=r.top, width=r.right-r.left, height=r.bottom-r.top))
        return rows
    finally:
        user.SetThreadDpiAwarenessContext(old)


def find_virtual_display(monitor_device_path, displays=None):
    """Require the configured virtual device on its own non-primary rectangle."""
    if not isinstance(monitor_device_path, str) or not monitor_device_path:
        return None
    try:
        rows = enumerate_displays() if displays is None else list(displays)
        candidates = [d for d in rows if d["path"].casefold() == monitor_device_path.casefold()]
        if len(candidates) != 1 or not any(d["primary"] is True for d in rows):
            return None
        screen = candidates[0]
        if (screen["primary"] is not False or not screen["name"] or
                screen["adapter"].casefold() != "virtual display driver" or
                screen["hardware"].casefold() != r"root\mttvdd" or
                screen["width"] < 640 or screen["height"] < 360):
            return None
        for d in rows:
            if d is screen:
                continue
            if d["name"].casefold() == screen["name"].casefold() or (
                    d["x"] < screen["x"] + screen["width"] and screen["x"] < d["x"] + d["width"]
                    and d["y"] < screen["y"] + screen["height"] and screen["y"] < d["y"] + d["height"]):
                return None
        return screen
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None
