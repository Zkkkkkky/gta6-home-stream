"""Only synthetic EXE files and a withdrawn Tk window are used here."""
import json
from pathlib import Path
import sys
import tempfile
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import launcher_dialog as dialog


class LaunchDialogTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        self.home = self.root / "测试 1"
        self.home.mkdir()
        self.exe = self.home / "vodka-launcher.exe"
        self.exe.touch()
        (self.home / "vodka.exe").touch()
        tequila_dir = self.root / "龙舌兰 0.8.1"
        tequila_dir.mkdir()
        self.tequila = tequila_dir / "tequila-launcher.exe"
        self.tequila.touch()
        (tequila_dir / "tequila.exe").touch()
        self.path = self.root / "launcher.json"
        self.fields = dict(launcherPath=str(self.exe), workingDirectory="", **dialog._suggest(str(self.exe)))
        self.previous = dict(self.fields, waitSeconds=42, customValue=True)
        self.original = json.dumps(self.previous, ensure_ascii=False).encode("utf-8-sig")
        self.path.write_bytes(self.original)
        self.backup = self.root / "launcher.json.bak"

    def test_vodka_defaults_and_backup(self):
        dialog._save(self.path, self.previous, self.fields)
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(saved["buttonId"], "topbar-launch")
        self.assertIn("开始游戏", saved["buttonNames"])
        self.assertEqual(saved["workingDirectory"], "")
        self.assertEqual(saved["waitSeconds"], 42)
        self.assertTrue(saved["customValue"])
        self.assertEqual(self.backup.read_bytes(), self.original)

    def test_alternate_game_and_explicit_workdir(self):
        fields = dict(self.fields, **dialog._suggest("Alternate.exe"))
        fields.update(workingDirectory=str(self.root), gameProcess="fresh-game.exe")
        profile = dialog._validate(self.path, {"waitSeconds": 0}, fields)
        self.assertEqual(profile["gameProcess"], "fresh-game.exe")
        self.assertEqual(profile["activation"], "commandLine")
        self.assertEqual(profile["arguments"], "")
        self.assertEqual(profile["waitSeconds"], 35)
        fields.update(activation="focusOnly", gameProcess=str(self.home / "vodka.exe"))
        self.assertEqual(dialog._validate(self.path, {}, fields)["activation"], "focusOnly")

    def test_tequila_names_and_non_button_cleanup(self):
        defaults = dialog._suggest("TEQUILA-LAUNCHER.EXE")
        self.assertEqual(defaults, {"activation": "invokeButton", "arguments": "--play",
                                    "gameProcess": r".\tequila.exe"})
        fields = dict(launcherPath=str(self.tequila), workingDirectory="", **defaults)
        saved = dialog._validate(self.path, self.previous, fields)
        self.assertEqual(saved["buttonId"], "topbar-launch")
        self.assertIn("开始游戏", saved["buttonNames"])
        for mode in ("commandLine", "focusOnly"):
            result = dialog._validate(self.path, saved, dict(fields, activation=mode))
            self.assertNotIn("buttonNames", result)
            self.assertNotIn("buttonId", result)

    def test_unrecognized_program_never_inherits_button_or_game(self):
        other = self.home / "other-launcher.exe"
        other.touch()
        defaults = dialog._suggest(str(other))
        self.assertEqual(defaults, {"activation": "commandLine", "arguments": "", "gameProcess": ""})
        previous = dialog._validate(self.path, self.previous, self.fields)
        fields = dict(self.fields, launcherPath=str(other), arguments="", gameProcess="another.exe")
        with self.assertRaisesRegex(ValueError, "未配置开始按钮"):
            dialog._validate(self.path, previous, fields)

    def test_validation_leaves_config_intact(self):
        for key, value in [
            ("launcherPath", str(self.home)), ("workingDirectory", "unknown"),
            ("gameProcess", ""), ("gameProcess", "bad*.exe"), ("gameProcess", "absent/game.exe"),
            ("activation", "invalid"),
        ]:
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                dialog._save(self.path, self.previous, {**self.fields, key: value})
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertFalse(self.backup.exists())

    def test_failed_replace_keeps_original(self):
        with patch.object(dialog.os, "replace", side_effect=OSError("locked")), self.assertRaises(OSError):
            dialog._save(self.path, self.previous, self.fields)
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertFalse(list(self.root.glob("launcher.json.*")))

    def exercise_window(self, save, before_close=None):
        parent = tk.Tk()
        parent.withdraw()
        self.addCleanup(parent.destroy)

        def check(window):
            self.assertFalse(window.winfo_ismapped())
            form, = window.winfo_children()
            entries = [w for w in form.winfo_children() if type(w) is ttk.Entry]
            self.assertEqual(len(entries), 4)
            self.assertEqual(entries[0].get(), dialog._read(self.path)["launcherPath"])
            if before_close:
                before_close(form, entries)
            if save:
                footer = next(w for w in form.winfo_children() if isinstance(w, tk.Frame))
                next(b for b in footer.winfo_children() if b.cget("text") == "保存").invoke()
            else:
                window.destroy()

        with (patch.object(tk.Toplevel, "deiconify"), patch.object(tk.Toplevel, "grab_set"),
              patch.object(parent, "wait_window", side_effect=check), patch.object(dialog.messagebox, "showerror") as error):
            self.assertEqual(dialog.edit_launcher(parent, self.path), save)
            error.assert_not_called()

    def test_withdrawn_form_cancel(self):
        self.exercise_window(False)
        self.assertFalse(self.backup.exists())
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_withdrawn_form_save(self):
        self.exercise_window(True)
        self.assertEqual(self.backup.read_bytes(), self.original)

    def test_file_picker_then_previous_launcher_roundtrip(self):
        def browse(form, entries):
            picker = next(w for w in form.winfo_children() if type(w) is ttk.Button and w.cget("text") == "浏览…")
            with patch.object(dialog.filedialog, "askopenfilename", return_value=str(self.tequila)):
                picker.invoke()
            self.assertEqual([entry.get() for entry in entries],
                             [str(self.tequila), "--play", r".\tequila.exe", ""])
            mode = next(w for w in form.winfo_children() if type(w) is ttk.Combobox)
            self.assertEqual(mode.get(), "自动开始游戏")

        def restore(form, entries):
            last = next(w for w in form.winfo_children() if type(w) is ttk.Button and w.cget("text") == "上次启动器")
            last.invoke()
            self.assertEqual([entry.get() for entry in entries],
                             [str(self.exe), "--play", r".\vodka.exe", ""])
            self.assertEqual(self.path.read_bytes(), tequila_bytes)
            self.assertEqual(self.backup.read_bytes(), self.original)

        self.exercise_window(True, browse)
        tequila_bytes = self.path.read_bytes()
        self.assertEqual(dialog._read(self.path)["launcherPath"], str(self.tequila))
        self.exercise_window(False, restore)
        self.assertEqual(self.path.read_bytes(), tequila_bytes)
        self.exercise_window(True, restore)
        self.assertEqual(dialog._read(self.path)["gameProcess"], r".\vodka.exe")
        self.assertEqual(self.backup.read_bytes(), tequila_bytes)


if __name__ == "__main__":
    unittest.main()
