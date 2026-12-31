"""Family LAN controller. Closing this window deliberately leaves Sunshine online."""
import ctypes
import json
import os
from pathlib import Path
import queue
import re
import sys
import threading
import time
import traceback
import tkinter as tk
from tkinter import messagebox, ttk

import host
from launcher_dialog import edit_launcher
from pairing_watch import PairingWatch
from remote_dialog import edit_remote, _read_status
from remote_path import PathMonitor, PathSample

PROFILE = host.ROOT / "launcher.json"
FONT = "Microsoft YaHei UI"
PAPER, INK, GREY, BLUE = "#ffffff", "#142540", "#52657a", "#1764d8"
DEFAULT_NOTE = "配对后手机可看到并操作整个桌面，请仅允许自己的设备。"


def panel_error(error):
    if isinstance(error, FileNotFoundError):
        if error.filename and Path(error.filename) == host.BIN / "sunshine.exe":
            if Path(error.filename).is_file():
                return "Windows 未能启动 Sunshine，配对列表暂时不可用。"
            return "找不到 sunshine.exe，请检查串流服务安装目录。"
        name = Path(error.filename).name if error.filename else "启动所需文件"
        return f"找不到 {name}，请检查安装目录。"
    return str(error)[:160] or "无法连接本机串流服务。"


def record_status(online, pending_count, paired_count, error=None):
    # No PIN, device IDs, passwords, server responses or local variables in diagnostics.
    info = dict(pid=os.getpid(), online=online, pending=pending_count,
                paired=paired_count if online else None)
    if error is not None:
        info.update(error=type(error).__name__,
                    filename=str(getattr(error, "filename", "") or ""),
                    trace=[f"{Path(x.filename).name}:{x.lineno}" for x in traceback.extract_tb(error.__traceback__)])
    try:
        host.RUNTIME.mkdir(exist_ok=True)
        (host.RUNTIME / "panel-status.json").write_text(json.dumps(info,ensure_ascii=False),"utf-8")
    except OSError:
        pass


class Panel:
    def __init__(self, root, test=False):
        self.root = root
        self.queue = queue.Queue()
        self.busy = False
        self.pairing = False
        self.submitted = None
        self.requests = []
        self.clients = []
        self.online = False
        self.dedicated = False
        self.test = test
        self.retries = 0
        self.watch = PairingWatch()
        self.path_monitor = PathMonitor()
        self.path_status = self.path_timer = None
        self.path_selection = (None, None)
        self.path_generation = 0
        self.path_refresh = 0
        self.address = ""
        root.title("GTA6 家庭串流")
        root.configure(bg=PAPER)
        root.resizable(False, False)
        root.option_add("*Font", "{Microsoft YaHei UI} 10")
        head = tk.Frame(root, bg=INK, padx=26, pady=19)
        head.pack(fill="x")
        tk.Label(head, text="GTA6   /   家庭串流", font=(FONT, 16, "bold"),
                 bg=INK, fg=PAPER).pack(side="left")
        self.status = tk.Label(head, text="正在启动…", font=(FONT, 10), bg=INK, fg="#b6c6de")
        self.status.pack(side="right")
        body = tk.Frame(root, bg=PAPER, padx=26, pady=19)
        body.pack(fill="both")

        def label(parent, text, color=INK, size=10, bold=False):
            return tk.Label(parent, text=text, bg=PAPER, fg=color, anchor="w", justify="left",
                            font=(FONT, size, "bold" if bold else "normal"))

        label(body, "1   安卓手机只需安装 GTA6-Home.apk", size=12, bold=True).pack(anchor="w")
        label(body, "连上家中 Wi-Fi，首次点「配对电脑」获取四位码。配对后点「开始游戏」。", GREY).pack(anchor="w", pady=(3, 0))
        label(body, "如果电脑地址变了，点手机上的地址，改成下方地址后点「保存」。", GREY).pack(anchor="w", pady=(3, 6))
        row = tk.Frame(body, bg=PAPER)
        row.pack(fill="x")
        self.ip = label(row, "正在查找家庭网卡…", BLUE, 19, True)
        self.ip.pack(side="left")
        ttk.Button(row, text="安卓安装包", command=lambda: os.startfile(host.ROOT / "mobile")).pack(side="right", ipady=3)
        ttk.Separator(body).pack(fill="x", pady=15)
        label(body, "2   核对设备，输入四位码并确认配对", size=12, bold=True).pack(anchor="w")
        self.request = label(body, "等待手机发来配对请求", GREY)
        self.request.pack(anchor="w", pady=(3, 8))
        row = tk.Frame(body, bg=PAPER)
        row.pack(fill="x")
        label(row, "手机显示的四位码", GREY).pack(side="left")
        self.pin = tk.Entry(row, width=7, font=("Consolas", 16), justify="center",
                            highlightbackground="#c2cede", highlightcolor=BLUE,
                            highlightthickness=1, bd=0, relief="flat")
        self.pin.pack(side="left", padx=13, ipady=4)
        self.pin.bind("<Return>", lambda _: self.approve())
        self.accept = tk.Button(row, text="确认配对", fg=PAPER, bg=BLUE, activebackground="#0d49a7",
                                activeforeground=PAPER, disabledforeground="#758699", relief="flat",
                                width=12, bd=0, command=self.approve, state="disabled")
        self.accept.pack(side="right", ipady=5)
        self.note = label(body, DEFAULT_NOTE, GREY, 9)
        self.note.configure(wraplength=self.ip.winfo_reqwidth()*4)
        self.note.pack(anchor="w", pady=(8, 0))
        ttk.Separator(body).pack(fill="x", pady=15)
        row = tk.Frame(body, bg=PAPER)
        row.pack(fill="x")
        self.launcher = label(row, "", INK, 10, True)
        self.launcher.pack(side="left")
        ttk.Button(row, text="更换启动器", command=self.edit).pack(side="right", ipady=3)
        row = tk.Frame(body, bg=PAPER)
        row.pack(fill="x", pady=(14, 0))
        self.devices = ttk.Button(row, text="设备读取中", command=self.manage, state="disabled")
        self.devices.pack(side="left", ipady=2)
        ttk.Button(row, text="异地串流", command=self.remote_settings).pack(side="left", padx=(8, 0), ipady=2)
        ttk.Button(row, text="查看说明", command=lambda: os.startfile(host.ROOT / "使用说明.txt")).pack(side="left", padx=8, ipady=2)
        self.action = ttk.Button(row, text="重新连接", command=self.restart)
        self.action.pack(side="right", ipady=2)
        self.path_label = label(body, "正在读取异地串流状态…", GREY, 9, True)
        self.path_label.config(wraplength=max(395, self.ip.winfo_reqwidth() * 3))
        self.path_label.pack(anchor="w", pady=(11, 0))
        backend = "Vibepollo" if host.vibepollo() else "Sunshine"
        label(body, f"关闭面板后仍可串流。停止服务请右键托盘的 {backend} 图标。", GREY, 9).pack(anchor="w", pady=(4, 0))
        self.refresh_profile()
        root.update_idletasks()
        root.geometry("+%d+%d" % (max(0, (root.winfo_screenwidth()-root.winfo_reqwidth())//2),
                                  max(0, (root.winfo_screenheight()-root.winfo_reqheight())//2)))
        if not test:
            self.restart()
            root.after(125, self.process)
            self.path_timer = root.after(1200, self.poll_path)

    def remote_settings(self):
        self.path_generation += 1
        if self.path_timer is not None:
            self.root.after_cancel(self.path_timer)
            self.path_timer = None
        self.path_label.config(text="正在核对异地串流设置…", fg=GREY)
        confirmed = edit_remote(self.root)
        if confirmed is not None:
            self.path_monitor = PathMonitor()
            self.path_selection = confirmed
        self.path_refresh = 0
        self.poll_path()

    def poll_path(self):
        """One serial worker per sample. Do not delay PIN/launcher processing."""
        self.path_timer = None
        generation, monitor = self.path_generation, self.path_monitor
        status, refresh, selection = self.path_status, self.path_refresh, self.path_selection

        def check():
            current, deadline = status, refresh
            try:
                if time.monotonic() >= deadline:
                    current = _read_status()
                    deadline = time.monotonic() + 30
                sample = monitor.sample(current, *selection)
            except Exception:
                current, deadline = None, 0
                sample = PathSample("unknown")

            def show():
                if generation != self.path_generation:
                    return
                self.path_status, self.path_refresh = current, deadline
                self.path_label.config(text=sample.label(), fg=BLUE if sample.kind == "direct" else GREY)
                self.path_timer = self.root.after(sample.interval * 1000, self.poll_path)
            self.queue.put(show)

        threading.Thread(target=check, daemon=True).start()

    def refresh_profile(self):
        try:
            cfg = json.loads(PROFILE.read_text("utf-8-sig"))
            name = Path(cfg["launcherPath"]).name
            self.launcher.config(text="启动程序   " + (name if len(name) < 28 else name[:24] + "…"))
        except (OSError, ValueError, KeyError):
            self.launcher.config(text="请重新选择启动程序")

    def edit(self):
        if edit_launcher(self.root, PROFILE):
            self.refresh_profile()
            self.note.config(text="已更新启动器，下次启动游戏时生效。", fg=BLUE)

    def restart(self):
        if self.busy:
            return
        self.retries = 0
        self.status.config(text="正在启动…", fg="#b6c6de")
        self.action.state(["disabled"])
        self.poll(start=True)

    def poll(self, start=False):
        if self.busy or (not start and not self.online):
            return
        self.busy = True
        allow_cleanup = not self.pairing

        def check():
            try:
                if start:
                    host.start()
                    self.dedicated = bool(host.vibepollo() and host.game_display())
                requests = host.pending()
                if allow_cleanup and not self.pairing:
                    requests = host.release_disconnected(self.watch, requests)
                else:
                    self.watch.stale([])
                self.queue.put((host.home_ip(), requests, host.api("clients/list")["named_certs"]))
            except Exception as exc:
                self.watch.stale([])
                self.queue.put(exc)
        threading.Thread(target=check, daemon=not start).start()

    def submit(self, work, done):
        def run():
            try:
                work()
                self.queue.put(lambda: done(None))
            except Exception as exc:
                self.queue.put(lambda error=exc: done(error))
        threading.Thread(target=run).start()

    def retry_start(self):
        if not self.online and not self.busy:
            self.poll(start=True)

    def wait_for_service(self):
        # After a failed launch, notice a service started separately. Do not
        # keep starting processes while the service stays down.
        if self.online or self.busy:
            return

        def probe():
            try:
                ready = host.running()
            except OSError:
                ready = False
            self.queue.put(self.retry_start if ready else
                           lambda: self.root.after(6000, self.wait_for_service))

        threading.Thread(target=probe, daemon=True).start()

    def process(self):
        try:
            result = self.queue.get_nowait()
        except queue.Empty:
            self.root.after(125, self.process)
            return
        if callable(result):
            result()
            self.root.after(125, self.process)
            return
        self.busy = False
        was_online = self.online
        old_requests = self.requests
        previous = (self.online, len(self.requests), len(self.clients))
        self.online = not isinstance(result, Exception)
        self.action.state(["!disabled"])
        if self.online:
            self.retries = 0
            self.address, self.requests, self.clients = result
            if not was_online:
                self.note.config(text=DEFAULT_NOTE, fg=GREY)
            online_text = "●  独立屏" if self.dedicated else "●  家庭网在线"
            if host.vibepollo():
                online_text += " · Xbox / PS5 自动"
            self.status.config(text=online_text if self.address else "未连接家庭网", fg="#7ce3ce")
            self.ip.config(text=self.address or "请检查家庭网线")
            self.devices.config(text=f"已配对设备  {len(self.clients)}", state="normal")
            self.action.config(text="断开串流", command=self.disconnect)
        else:
            self.requests, self.clients = [], []
            saved = host.saved_device_count()
            self.devices.config(text=f"离线 · 已保存 {saved} 台" if saved else "设备未读取", state="disabled")
            self.status.config(text="未连接", fg="#ffcc98")
            self.ip.config(text=host.home_ip() or "未连接家庭网")
            message = panel_error(result)
            if self.retries < 3 and isinstance(result, OSError):
                self.retries += 1
                self.root.after(2000 * self.retries, self.retry_start)
                message += " 正在自动重试…"
            else:
                message += " 请点「重新连接」。"
                if isinstance(result, FileNotFoundError):
                    self.root.after(6000, self.wait_for_service)
            self.note.config(text=message, fg="#ad3819")
            self.action.config(text="重新连接", command=self.restart)
        current = (self.online, len(self.requests), len(self.clients))
        if not self.test and (current != previous or not self.online):
            record_status(*current, None if self.online else result)
        if old_requests and old_requests != self.requests:
            self.pin.delete(0, "end")
            if self.online and not self.pairing and not self.requests and self.submitted is None:
                self.note.config(text="上一次请求已结束。请在手机点「配对电脑」，输入新显示的四位码。", fg=GREY)
        if self.requests and self.requests != old_requests and not self.pairing:
            self.note.config(text=DEFAULT_NOTE, fg=GREY)
        if self.online and host.vibepollo():
            self.request.config(text="已配对的手机可直接开始。新配对请先核对托盘通知和手机四位码。", fg=GREY)
            self.accept.config(state="disabled" if self.pairing else "normal", bg=BLUE)
        elif len(self.requests) == 1:
            req = self.requests[0]
            self.request.config(text=f"待配对   {req['address']}    {req['name'][:22]}", fg=BLUE)
            can_pair = not self.pairing and req["id"] != self.submitted
            self.accept.config(state="normal" if can_pair else "disabled", bg=BLUE)
        else:
            self.request.config(text="串流服务未连接，暂时无法读取配对列表。" if not self.online else
                                "有多个请求，请每次只连接一部手机。" if self.requests else "等待手机发来配对请求", fg=GREY)
            self.accept.config(state="disabled", bg="#e1e7ef")
        self.root.after(1400, self.poll)
        self.root.after(125, self.process)

    def approve(self):
        manual = host.vibepollo()
        if self.pairing or not self.online:
            return
        if not manual and (len(self.requests) != 1 or self.requests[0]["id"] == self.submitted):
            return
        item = None if manual else self.requests[0]
        pin = self.pin.get().strip()
        if not re.fullmatch("[0-9]{4}", pin):
            self.note.config(text="请输入手机上显示的四位数字。", fg="#ad3819")
            return
        self.pairing = True
        self.accept.config(state="disabled")
        self.pin.delete(0, "end")
        self.note.config(text="正在配对…", fg=GREY)
        def done(error):
            self.pairing = False
            if error:
                message = "请先核对手机上的连接状态，再尝试重新配对。"
                if manual and isinstance(error, RuntimeError):
                    message = str(error)
                self.note.config(text=message, fg="#ad3819")
                return
            self.submitted = None if manual else item["id"]
            self.note.config(text="配对成功后，请在手机上点「开始游戏」。", fg=BLUE)
        if manual:
            import vibepollo_pair
            self.submit(lambda: vibepollo_pair.pair(host.api, pin), done)
        else:
            self.submit(lambda: host.pair(pin, item["id"], "手机 · " + item["address"]), done)

    def disconnect(self):
        if messagebox.askokcancel("断开串流", "断开当前手机连接并结束本次串流？游戏会继续运行。", parent=self.root):
            def done(error):
                if error:
                    messagebox.showerror("未能断开", str(error), parent=self.root)
                else:
                    self.note.config(text="本次串流已断开。手机可以重新连接。", fg=BLUE)
            self.submit(lambda: host.api("apps/close", {}), done)

    def manage(self):
        if not self.online:
            return
        if not self.clients:
            messagebox.showinfo("已配对设备", "目前没有已配对的手机。", parent=self.root)
            return
        dialog = tk.Toplevel(self.root)
        dialog.title("已配对设备")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        dialog.grab_set()

        def remove(client):
            if not self.online or not any(c["uuid"] == client["uuid"] for c in self.clients):
                dialog.destroy()
                return
            if messagebox.askyesno("取消配对", "取消此设备的访问权限？下次连接需要重新配对。", parent=dialog):
                try:
                    if not host.api("clients/unpair", {"uuid": client["uuid"]})["status"]:
                        raise RuntimeError("请刷新后重试")
                    dialog.destroy()
                except Exception as exc:
                    messagebox.showerror("取消失败", str(exc), parent=dialog)
        for i, client in enumerate(self.clients):
            tk.Label(dialog, text=client["name"]).grid(row=i, column=0, padx=18, pady=12)
            ttk.Button(dialog, text="取消配对", command=lambda c=client: remove(c)).grid(row=i, column=1, padx=18)


if __name__ == "__main__":
    ctypes.windll.user32.SetProcessDPIAware()
    window = tk.Tk()
    if "--self-test" in sys.argv:
        window.withdraw()
        panel = Panel(window, test=True)
        assert "启动程序" in panel.launcher["text"]
        window.destroy()
    else:
        Panel(window)
        window.mainloop()
