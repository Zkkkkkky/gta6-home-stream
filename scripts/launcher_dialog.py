"""Edit the game launch profile without modifying Sunshine or the game."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import filedialog, messagebox, ttk


MODES = {
    "invokeButton": ("自动开始游戏", "适配 VODKA 和 Tequila。游戏已运行时直接回到游戏。"),
    "commandLine": ("命令行启动", "游戏未运行时执行启动程序和参数。适合直接启动游戏或支持命令行的启动器。"),
    "focusOnly": ("只显示启动器", "打开或切回启动器，随后在手机上手动开始游戏。"),
}
PLAY_NAMES = ["开始游戏", "Play", "Play game"]
AUTO_GAMES = {
    "vodka-launcher.exe": r".\vodka.exe",
    "tequila-launcher.exe": r".\tequila.exe",
}


def _suggest(exe: str) -> dict:
    game = AUTO_GAMES.get(Path(exe).name.lower())
    if game:
        return {"activation": "invokeButton", "arguments": "--play", "gameProcess": game}
    return {"activation": "commandLine", "arguments": "", "gameProcess": ""}


def _resolve(base: Path, text: str) -> Path:
    expanded = os.path.expandvars(text.strip().strip('"'))
    return (base / expanded).resolve()


def _validate(config_path: Path, previous: dict, fields: dict) -> dict:
    exe = _resolve(config_path.parent, fields["launcherPath"])
    if exe.suffix.lower() != ".exe" or not exe.is_file():
        raise ValueError("请选择已存在的 .exe 启动程序。")
    work = fields["workingDirectory"].strip().strip('"')
    folder = _resolve(exe.parent, work) if work else exe.parent
    if not folder.is_dir():
        raise ValueError("找不到工作目录。留空即可使用启动程序所在目录。")
    game = fields["gameProcess"].strip().strip('"')
    if not game or Path(game).suffix.lower() != ".exe" or not Path(game).stem:
        raise ValueError("请填写实际游戏的进程名，包含 .exe 后缀。")
    if "/" in game or "\\" in game:
        if not _resolve(folder, game).is_file():
            raise ValueError("找不到指定的游戏文件。也可以只填进程名，例如 tequila.exe。")
    elif any(char in game for char in '<>:"|?*'):
        raise ValueError("游戏进程名包含无效字符。")
    if fields["activation"] not in MODES:
        raise ValueError("请选择启动方式。")
    timeout = previous.get("waitSeconds")
    if type(timeout) is not int or not 1 <= timeout <= 300:
        timeout = 35
    result = dict(previous)
    result.update(
        launcherPath=str(exe), workingDirectory=work, gameProcess=game,
        arguments=fields["arguments"], activation=fields["activation"], waitSeconds=timeout,
    )
    if fields["activation"] != "invokeButton":
        result.pop("buttonId", None)
        result.pop("buttonNames", None)
    elif exe.name.lower() in AUTO_GAMES:
        result.update(buttonId="topbar-launch", buttonNames=PLAY_NAMES)
    elif not (previous.get("launcherPath") == str(exe) and previous.get("buttonId") and previous.get("buttonNames")):
        raise ValueError("此程序未配置开始按钮。请选择命令行启动或只显示启动器。")
    return result


def _replace(path: Path, contents: bytes) -> None:
    stream = tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".", delete=False)
    try:
        with stream:
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(stream.name, path)
    finally:
        Path(stream.name).unlink(missing_ok=True)


def _save(path: Path, previous: dict, fields: dict) -> None:
    profile = _validate(path, previous, fields)
    contents = (json.dumps(profile, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    if path.is_file():
        _replace(path.with_name(path.name + ".bak"), path.read_bytes())
    _replace(path, contents)


def _read(path: Path) -> dict:
    profile = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(profile, dict) or not isinstance(profile.get("activation", ""), str):
        raise ValueError("启动配置格式不正确。")
    return profile


def edit_launcher(parent, config_path: Path) -> bool:
    """Block until the user saves or cancels. A saved profile takes effect on next launch."""
    path = Path(config_path).resolve()
    backup = path.with_name(path.name + ".bak")
    try:
        previous = _read(path) if path.exists() else {}
    except (OSError, ValueError) as exc:
        messagebox.showerror("无法读取启动配置", str(exc), parent=parent)
        return False

    window = tk.Toplevel(parent)
    window.withdraw()
    window.title("更换启动器")
    window.transient(parent)
    window.resizable(False, False)
    paper, ink, muted, blue = "#ffffff", "#142540", "#52657a", "#1764d8"
    font = ("Microsoft YaHei UI", 10)
    window.configure(bg=paper)
    form = tk.Frame(window, bg=paper, padx=24, pady=20)
    form.grid(sticky="nsew")
    form.columnconfigure(1, weight=1)
    saved = False

    def label(text="", **kwargs):
        defaults = dict(bg=paper, fg=ink, font=font, anchor="w", justify="left")
        return tk.Label(form, text=text, **(defaults | kwargs))

    label("游戏启动设置", font=(font[0], 15, "bold")).grid(row=0, column=0, columnspan=3, sticky="w")
    label("手机上的入口不变，保存后下次启动生效。", fg=muted).grid(
        row=1, column=0, columnspan=3, sticky="w", pady=(2, 14))
    values = {name: tk.StringVar(window, value=previous.get(name) or "") for name in (
        "launcherPath", "arguments", "workingDirectory", "gameProcess")}
    mode_keys = list(MODES)
    mode = ttk.Combobox(form, state="readonly", values=[v[0] for v in MODES.values()], font=font)
    current = previous.get("activation", "focusOnly")
    mode.current(mode_keys.index(current) if current in MODES else mode_keys.index("focusOnly"))
    note = label(MODES[mode_keys[mode.current()]][1], fg=muted, font=(font[0], 9))
    last_exe = values["launcherPath"].get()

    def change_mode(event=None):
        key = mode_keys[mode.current()]
        note.configure(text=MODES[key][1])
        if key == "focusOnly" and values["arguments"].get().strip() == "--play":
            values["arguments"].set("")
        if key == "invokeButton":
            for field, default in _suggest(values["launcherPath"].get().strip().strip('"')).items():
                if field in values and not values[field].get():
                    values[field].set(default)

    def change_exe(event=None):
        nonlocal last_exe
        chosen = values["launcherPath"].get().strip().strip('"')
        if not chosen or Path(chosen) == Path(last_exe):
            return
        defaults = _suggest(chosen)
        for field in ("arguments", "gameProcess"):
            values[field].set(defaults[field])
        mode.current(mode_keys.index(defaults["activation"]))
        change_mode()
        values["workingDirectory"].set("")
        last_exe = chosen

    def restore_previous():
        nonlocal previous, last_exe
        try:
            stored = _read(backup)
            if not stored.get("launcherPath") or not stored.get("gameProcess"):
                raise ValueError("备份没有完整的启动器信息。")
        except (OSError, ValueError) as exc:
            messagebox.showerror("无法读取上次启动器", str(exc), parent=window)
            return
        # Only update the form. Save still validates the paths and backs up the current file.
        previous = stored
        for key, value in values.items():
            value.set(stored.get(key) or "")
        last_exe = values["launcherPath"].get()
        key = stored.get("activation")
        mode.current(mode_keys.index(key if key in MODES else "focusOnly"))
        note.configure(text=MODES[mode_keys[mode.current()]][1])
        exe_input.xview_moveto(1)

    def browse(field):
        if field == "workingDirectory":
            choice = filedialog.askdirectory(parent=window, title="选择工作目录", mustexist=True)
        else:
            title = "选择启动程序" if field == "launcherPath" else "选择游戏进程对应的程序"
            choice = filedialog.askopenfilename(parent=window, title=title, filetypes=[("可执行程序", "*.exe")])
        if choice:
            values[field].set(str(Path(choice)))
            if field == "launcherPath":
                change_exe()

    def add_field(row, field, name, can_browse=True):
        label(name).grid(row=row, column=0, sticky="w", padx=(0, 14))
        entry = ttk.Entry(form, font=font, width=42, textvariable=values[field])
        entry.grid(row=row, column=1, columnspan=1 if can_browse else 2, sticky="ew", pady=6, ipady=3)
        if can_browse:
            ttk.Button(form, text="浏览…", command=lambda: browse(field), width=8).grid(
                row=row, column=2, sticky="nsew", padx=(8, 0), pady=6)
        return entry

    exe_input = add_field(2, "launcherPath", "启动程序")
    exe_input.bind("<FocusOut>", change_exe)
    label("启动方式").grid(row=3, column=0, sticky="w")
    mode.grid(row=3, column=1, columnspan=2, sticky="ew", pady=6, ipady=2)
    mode.bind("<<ComboboxSelected>>", change_mode)
    note.grid(row=4, column=1, columnspan=2, sticky="w", pady=(0, 6))
    add_field(5, "arguments", "启动参数", False)
    add_field(6, "gameProcess", "游戏进程")
    label("填写进程名或完整路径，用于重连时识别已运行的游戏。", fg=muted, font=(font[0], 9)).grid(
        row=7, column=1, columnspan=2, sticky="w", pady=(0, 6))
    add_field(8, "workingDirectory", "工作目录")
    label("留空时使用启动程序所在目录。", fg=muted, font=(font[0], 9)).grid(
        row=9, column=1, columnspan=2, sticky="w")

    def save(event=None):
        nonlocal saved
        change_exe()
        fields = {key: value.get() for key, value in values.items()}
        fields["activation"] = mode_keys[mode.current()]
        try:
            _save(path, previous, fields)
        except (ValueError, OSError) as exc:
            messagebox.showerror("无法保存", str(exc), parent=window)
            return
        saved = True
        window.destroy()

    ttk.Button(form, text="上次启动器", command=restore_previous,
               state="normal" if backup.is_file() else "disabled").grid(
        row=10, column=0, sticky="w", pady=(22, 0), ipady=3)
    footer = tk.Frame(form, bg=paper)
    footer.grid(row=10, column=1, columnspan=2, sticky="e", pady=(22, 0))
    tk.Button(footer, text="取消", font=font, command=window.destroy, bg="#eef2f7", fg=ink,
              relief="flat", padx=18, pady=6).pack(side="left", padx=(0, 8))
    tk.Button(footer, text="保存", font=font, command=save, bg=blue, fg="white",
              activebackground="#114ca9", activeforeground="white", relief="flat", padx=22, pady=6).pack(side="left")
    window.bind("<Escape>", lambda event: window.destroy())
    window.bind("<Return>", save)
    window.update_idletasks()
    x = parent.winfo_rootx() + (parent.winfo_width() - window.winfo_reqwidth()) // 2
    y = parent.winfo_rooty() + (parent.winfo_height() - window.winfo_reqheight()) // 2
    window.geometry(f"+{max(0, x)}+{max(0, y)}")
    window.deiconify()
    window.grab_set()
    exe_input.focus_set()
    parent.wait_window(window)
    return saved
