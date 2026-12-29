"""Select a single Tailscale phone. Only the firewall helper runs elevated."""
import ctypes as ct
from ctypes import wintypes as wt
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network
import json
from pathlib import Path
import queue
import subprocess
import threading
import tkinter as tk
from tkinter import messagebox, ttk

import remote_policy
import tailnet


SCRIPT = Path(__file__).resolve().with_name("Remote-Stream.ps1")
POOL = IPv4Network("100.64.0.0/10")
PAPER, INK, GREY, BLUE, RED = "#ffffff", "#142540", "#52657a", "#1764d8", "#ad3819"
FONT = "Microsoft YaHei UI"


@dataclass(frozen=True)
class Status:
    enabled: bool
    phone: str = ""
    computer: str = ""


def _command(*args):
    directory = ct.create_unicode_buffer(32768)
    length = ct.WinDLL("kernel32.dll").GetSystemDirectoryW(directory, len(directory))
    if not 0 < length < len(directory) or not SCRIPT.is_file():
        raise RuntimeError("找不到异地串流脚本或 Windows PowerShell，请检查安装目录。")
    exe = Path(directory.value) / "WindowsPowerShell/v1.0/powershell.exe"
    return [str(exe), "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-ExecutionPolicy", "RemoteSigned",
            "-File", str(SCRIPT), "-Mode", *args]


def _read_status():
    try:
        result = subprocess.run(_command("Status"), cwd=SCRIPT.parent, timeout=20, check=True,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        data = json.loads(result.stdout.decode("ascii"))
        state = Status(data["enabled"], data["phone"], data["computer"])
        if (type(state.enabled) is not bool or not isinstance(state.phone, str)
                or not isinstance(state.computer, str)):
            raise ValueError
        if state.enabled and (state.phone == state.computer or IPv4Address(state.phone) not in POOL
                              or IPv4Address(state.computer) not in POOL):
            raise ValueError
        return state if state.enabled else Status(False)
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError):
        raise RuntimeError("无法读取异地串流状态，请刷新重试。") from None


class _ShellExecuteInfo(ct.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD), ("fMask", wt.ULONG), ("hwnd", wt.HWND),
        ("lpVerb", wt.LPCWSTR), ("lpFile", wt.LPCWSTR), ("lpParameters", wt.LPCWSTR),
        ("lpDirectory", wt.LPCWSTR), ("nShow", ct.c_int), ("hInstApp", wt.HINSTANCE),
        ("lpIDList", wt.LPVOID), ("lpClass", wt.LPCWSTR), ("hkeyClass", wt.HKEY),
        ("dwHotKey", wt.DWORD), ("hIcon", wt.HANDLE), ("hProcess", wt.HANDLE),
    ]


def _runas(command):
    # NOCLOSEPROCESS | NOASYNC | FLAG_NO_UI. SW_HIDE hides PowerShell, never the UAC prompt.
    info = _ShellExecuteInfo(cbSize=ct.sizeof(_ShellExecuteInfo), fMask=0x40 | 0x100 | 0x400,
                             lpVerb="runas", lpFile=command[0], nShow=0,
                             lpParameters=subprocess.list2cmdline(command[1:]),
                             lpDirectory=str(SCRIPT.parent))
    shell = ct.WinDLL("shell32.dll", use_last_error=True)
    kernel = ct.WinDLL("kernel32.dll", use_last_error=True)
    ole = ct.OleDLL("ole32.dll")
    ole.CoUninitialize.restype = None
    ole.CoInitializeEx(None, 2)
    try:
        if not shell.ShellExecuteExW(ct.byref(info)):
            if ct.get_last_error() == 1223:
                raise RuntimeError("已取消管理员授权。")
            raise OSError
        if not info.hProcess:
            raise OSError
        handle = wt.HANDLE(info.hProcess)
        try:
            code = wt.DWORD()
            result = kernel.WaitForSingleObject(handle, 120000)
            if result == 258:  # WAIT_TIMEOUT
                raise RuntimeError("管理员脚本仍在运行，请稍后刷新检查。")
            if result != 0 or not kernel.GetExitCodeProcess(handle, ct.byref(code)):
                raise OSError
            return code.value
        finally:
            kernel.CloseHandle(handle)
    finally:
        ole.CoUninitialize()


def _enable_command(network, phone):
    # Only stable identifiers and canonical IP addresses may enter the argument list.
    if (phone not in network.phones or phone.address == network.address
            or phone.node_id == network.node_id
            or not tailnet.valid_identity(network.address, network.node_id)
            or not tailnet.valid_identity(phone.address, phone.node_id)):
        raise RuntimeError("设备信息无效，请刷新后重新选择。")
    return _command("Enable", "-ComputerIP", network.address, "-PhoneIP", phone.address,
                    "-PhoneID", phone.node_id, "-ComputerID", network.node_id)


def _change(network, phone):
    """Always query the actual state after elevation, even on cancellation or failure."""
    desired = Status(True, phone.address, network.address) if phone else Status(False)
    error = ""
    try:
        command = _enable_command(network, phone) if phone else _command("Disable")
        if _runas(command) != 0:
            error = "设置未完成，请检查管理员授权和防火墙规则。"
    except RuntimeError as exc:
        error = str(exc)
    except OSError:
        error = "无法运行管理员脚本，请检查安装目录和权限。"
    try:
        actual = _read_status()
    except RuntimeError as exc:
        return None, str(exc)
    if not error and actual != desired:
        error = "实际状态与所选设置不符，请刷新检查。"
    return actual, error


def _load():
    """An offline Tailscale client must never prevent removal of existing rules."""
    status = network = None
    errors = []
    try:
        status = _read_status()
    except RuntimeError as exc:
        errors.append(str(exc))
    try:
        network = tailnet.discover()
        if not network.phones and not (status and status.enabled):
            errors.append("没有可选手机，请在安卓手机上登录同一 Tailscale 账号。")
    except RuntimeError as exc:
        errors.append(str(exc))
    return status, network, " ".join(errors)


def _phone_label(phone):
    name = phone.name if len(phone.name) <= 18 else phone.name[:17] + "…"
    return f"{phone.address}    {name}    {'在线' if phone.online else '离线'}"


class _PolicyView:
    """Keep the optional netmap query independent of the Windows controls."""
    def __init__(self, body, label, width):
        self.body = body
        self.timer = None
        self.selection = None
        row = tk.Frame(body, bg=PAPER)
        row.pack(fill="x")
        self.title = tk.Label(row, text="Tailscale 专网策略", bg=PAPER, fg=INK, font=(FONT, 10, "bold"))
        self.title.pack(side="left")
        self.copy = ttk.Button(row, text="复制授权规则", state="disabled", command=self.copy_grant)
        self.copy.pack(side="right", ipady=2)
        self.help = label("", GREY, 9, height=3, wraplength=width)
        self.help.pack(fill="x", pady=(3, 10))

    def clear(self):
        if self.timer is not None:
            self.body.after_cancel(self.timer)
            self.timer = None
        self.selection = None
        self.copy.config(state="disabled", text="复制授权规则")
        self.title.config(text="Tailscale 专网策略", fg=INK)
        self.help.config(text="")

    def check(self, network, phone, *, copying=False):
        self.clear()
        if not phone or not network:
            self.help.config(text="选择手机后，检查此手机到电脑的专网访问权限。")
            return
        self.help.config(text="正在重新核对设备和缺失端口…" if copying else "正在检查所选手机的串流端口…")
        results = queue.SimpleQueue()

        def read():
            results.put(remote_policy.check(network, phone))

        def poll():
            try:
                missing = results.get_nowait()
            except queue.Empty:
                self.timer = self.body.after(100, poll)
                return
            self.timer = None
            if missing is None:
                self.title.config(text="Tailscale 专网策略无法确认", fg=RED)
                self.help.config(text="无法核实当前电脑、手机或专网规则。请点「刷新」后重新选择手机。")
            elif not missing:
                self.title.config(text="Tailscale 已放行所选手机的串流端口", fg=BLUE)
                self.help.config(text="已核对电脑端收到的专网策略。实际连接请在手机上检测。")
            else:
                self.title.config(text="Tailscale 尚未放行所选手机的全部端口", fg=RED)
                self.selection = network, phone
                self.copy.config(state="normal")
                self.help.config(text="缺少  " + "  ".join(missing) +
                                 "\n在 Tailscale 管理台的 Access controls 中，将规则追加到 grants 数组，"
                                 "保留原有规则。保存后点「刷新」。")
                if copying:
                    self._copy_verified(remote_policy.grant(network, phone, missing))

        def start():
            threading.Thread(target=read, daemon=True).start()
            self.timer = self.body.after(100, poll)

        # A rapid change of selection cancels the old timer and drops the old result.
        self.timer = self.body.after(200, start)

    def copy_grant(self):
        # Never copy a stored rule. A new selection or refresh cancels this callback.
        if self.selection:
            self.check(*self.selection, copying=True)

    def _copy_verified(self, rule):
        try:
            self.body.clipboard_clear()
            self.body.clipboard_append(rule)
            self.copy.config(text="已复制规则")
        except tk.TclError:
            messagebox.showerror("复制失败", "无法访问剪贴板，请重试。", parent=self.body)


class _Dialog:
    policy = None

    def __init__(self, parent):
        self.status = self.network = None
        self.authorized = None
        self.timer = None
        self.saving = False
        self.window = win = tk.Toplevel(parent)
        win.withdraw()
        win.title("异地串流")
        win.transient(parent)
        win.resizable(False, False)
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda _: self.close())
        body = tk.Frame(win, bg=PAPER, padx=24, pady=20)
        body.pack(fill="both")

        def label(text, color=INK, size=10, bold=False, **kwargs):
            return tk.Label(body, text=text, bg=PAPER, fg=color, anchor="w", justify="left",
                            font=(FONT, size, "bold" if bold else "normal"), **kwargs)

        label("异地串流", size=15, bold=True).pack(anchor="w")
        label("先在家中完成配对，再让电脑和手机登录同一 Tailscale 账号。", GREY).pack(
            anchor="w", pady=(4, 14))
        self.summary = label("正在读取设置…", bold=True)
        self.summary.pack(anchor="w")
        self.address = label("正在查找本机地址…", BLUE, 14, True)
        self.address.pack(anchor="w", pady=(5, 0))
        label("外出时保持两端的 Tailscale 在线，在手机上使用这台电脑的专网地址。", GREY, 9).pack(
            anchor="w", pady=(4, 14))
        ttk.Separator(body).pack(fill="x")
        label("允许异地连接的安卓手机", bold=True).pack(anchor="w", pady=(14, 6))
        self.choice = ttk.Combobox(body, state="disabled", width=48, font=(FONT, 10))
        self.choice.pack(fill="x", ipady=3)
        self.choice.bind("<<ComboboxSelected>>", lambda _: self._buttons())
        width = max(400, self.choice.winfo_reqwidth())
        self.note = label("", GREY, 9, height=2, wraplength=width)
        self.note.pack(fill="x", pady=(4, 8))
        ttk.Separator(body).pack(fill="x", pady=(0, 8))
        self.policy = _PolicyView(body, label, width)
        row = tk.Frame(body, bg=PAPER)
        row.pack(fill="x")
        self.refresh = ttk.Button(row, text="刷新", command=self.load)
        self.refresh.pack(side="left", ipady=3)
        self.done = ttk.Button(row, text="返回", command=self.close)
        self.done.pack(side="right", ipady=3)
        self.enable = ttk.Button(row, text="启用异地串流", command=lambda: self.confirm(True))
        self.enable.pack(side="right", padx=8, ipady=3)
        self.disable = ttk.Button(row, text="关闭异地串流", command=lambda: self.confirm(False))
        self.disable.pack(side="right", ipady=3)
        win.update_idletasks()
        x = parent.winfo_rootx() + (parent.winfo_width() - win.winfo_reqwidth()) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - win.winfo_reqheight()) // 2
        win.geometry(f"+{max(0, x)}+{max(0, y)}")
        win.deiconify()
        win.grab_set()
        self.load()

    def close(self):
        if self.saving:
            return
        if self.timer is not None:
            self.window.after_cancel(self.timer)
        if self.policy:
            self.policy.clear()
        self.window.destroy()

    def _start(self, work, saving=False):
        if self.timer is not None:
            return
        self.saving = saving
        if self.policy:
            self.policy.clear()
        for widget in (self.refresh, self.enable, self.disable, self.choice):
            widget.config(state="disabled")
        self.done.config(state="disabled" if saving else "normal")
        self.note.config(text="请确认 Windows 管理员授权，正在核实设置…" if saving
                         else "正在读取设置和查找手机…", fg=GREY)
        results = queue.SimpleQueue()

        def run():
            try:
                results.put(work())
            except Exception:
                results.put((None, None, "无法确认异地串流状态，请刷新重试。"))

        def poll():
            try:
                result = results.get_nowait()
            except queue.Empty:
                self.timer = self.window.after(100, poll)
                return
            self.timer = None
            if saving and result[0] is not None and not result[2]:
                # Retain only the pair explicitly confirmed by this dialog.
                selected = self._selected() if result[0].enabled else None
                self.authorized = ((tailnet.Snapshot(self.network.address, self.network.node_id,
                                                     (selected,)), selected)
                                   if selected else (None, None))
            self.saving = False
            self._show(*result)

        threading.Thread(target=run, daemon=not saving).start()
        self.timer = self.window.after(100, poll)

    def load(self):
        self._start(_load)

    def _show(self, status, network, error):
        self.status, self.network = status, network
        phones = network.phones if network else ()
        if status is None:
            self.summary.config(text="Windows 防火墙状态未知", fg=RED)
        elif status.enabled:
            self.summary.config(text=f"Windows 防火墙已放行    仅手机  {status.phone}", fg=INK)
            if network and status.computer != network.address and not error:
                error = "电脑专网地址已变更，请核对手机后点「更新授权」。"
            if network and not any(p.address == status.phone for p in phones) and not error:
                error = "已授权的手机不在设备列表中。请关闭异地串流或更换授权手机。"
        else:
            self.summary.config(text="Windows 已关闭异地访问    仅限家庭网", fg=INK)
        computer = network.address if network else "暂不可用"
        self.address.config(text=f"电脑专网地址   {computer}")
        self.choice.config(values=[_phone_label(p) for p in phones],
                           state="readonly" if phones else "disabled")
        self.choice.set("请选择一部手机" if phones else "没有可选手机")
        for i, phone in enumerate(phones):
            if len(phones) == 1 or (status and status.phone == phone.address):
                self.choice.current(i)
                break
        self.refresh.config(state="normal")
        self.done.config(state="normal")
        hint = ("可选择离线手机。获准的手机可操作整个桌面，请核对设备地址。" if phones
                else "连接 Tailscale 后点「刷新」查找手机。")
        self.note.config(text=error or hint, fg=RED if error else GREY)
        self._buttons()

    def _selected(self):
        index = self.choice.current()
        if self.network and 0 <= index < len(self.network.phones):
            return self.network.phones[index]
        return None

    def _buttons(self):
        if self.timer is not None:
            return
        phone = self._selected()
        active = self.status and self.status.enabled
        self.disable.config(state="normal" if active or self.status is None else "disabled")
        self.enable.config(text="更新授权" if active else "启用异地串流",
                           state="normal" if self.status and phone else "disabled")
        if self.policy:
            self.policy.check(self.network, phone)

    def confirm(self, enable):
        if self.timer is not None:
            return
        network = self.network
        if enable:
            phone = self._selected()
            if not phone or self.status is None:
                return
            question = (f"只允许这部手机异地连接电脑 {network.address}？\n\n"
                        f"{_phone_label(phone)}\n\n配对后手机可操作整个桌面。")
            if self.status.enabled and (phone.address != self.status.phone
                                        or network.address != self.status.computer):
                question += (f"\n本次只更新本机防火墙，原授权 {self.status.phone} → {self.status.computer} 将移除。"
                             "\n若曾手动添加 Tailscale 授权，请在管理台单独删除旧规则。")
        else:
            phone = None
            question = ("关闭异地串流？本次只更新本机防火墙，家庭网串流和已有配对将保留。"
                        "\n\n若曾手动添加 Tailscale 授权，请在管理台单独删除旧规则。")
        if not messagebox.askyesno("确认异地串流设置", question, parent=self.window, default="no"):
            return

        def change():
            actual, error = _change(network, phone)
            return actual, network, error

        self._start(change, saving=True)


def edit_remote(parent):
    dialog = _Dialog(parent)
    parent.wait_window(dialog.window)
    return dialog.authorized
