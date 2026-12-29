"""Simulate the remote settings flow without Tk, external processes or UAC."""
import ctypes as ct
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import remote_dialog as dialog
import tailnet


PHONE = tailnet.Phone("100.72.3.6", "n12345678CNTRL", "我的手机 & '备用'", False)
OTHER = tailnet.Phone("100.72.3.5", "n87654321CNTRL", "另一部手机", True)
NETWORK = tailnet.Snapshot("100.72.3.4", "nabc12345CNTRL", (OTHER, PHONE))
ACTIVE = dialog.Status(True, PHONE.address, NETWORK.address)
OFF = dialog.Status(False)


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.run = self.enterContext(patch.object(dialog.subprocess, "run"))
        self.discover = self.enterContext(patch.object(tailnet, "discover", return_value=NETWORK))
        self.elevate = self.enterContext(patch.object(dialog, "_runas", return_value=0))
        self.enterContext(patch.object(Path, "is_file", return_value=True))
        kernel = self.enterContext(patch.object(ct, "WinDLL")).return_value

        def system_directory(buffer, _size):
            buffer.value = r"C:\Windows\System32"
            return len(buffer.value)

        kernel.GetSystemDirectoryW.side_effect = system_directory
        self.status(ACTIVE)

    def status(self, state):
        self.run.return_value.stdout = json.dumps(vars(state)).encode("ascii")

    def test_status_is_unelevated_and_output_is_checked(self):
        self.assertEqual(dialog._load(), (ACTIVE, NETWORK, ""))
        command = self.run.call_args.args[0]
        self.assertTrue(Path(command[0]).is_absolute())
        self.assertEqual(command[-4:], ["-File", str(dialog.SCRIPT), "-Mode", "Status"])
        self.assertTrue(self.run.call_args.kwargs["check"])
        self.assertTrue(self.run.call_args.kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW)
        for value in (b"??", b"null", b'{"enabled":"false","phone":"","computer":""}',
                      b'{"enabled":true,"phone":"192.168.1.1","computer":"100.72.3.4"}'):
            self.run.return_value.stdout = value
            with self.subTest(value=value), self.assertRaises(RuntimeError):
                dialog._read_status()
        self.run.side_effect = subprocess.CalledProcessError(1, ["test"])
        with self.assertRaises(RuntimeError):
            dialog._read_status()
        self.elevate.assert_not_called()

    def test_offline_phone_authorized_with_only_the_declared_arguments(self):
        self.assertEqual(dialog._change(NETWORK, PHONE), (ACTIVE, ""))
        command = self.elevate.call_args.args[0]
        self.assertEqual(command[command.index("-File"):], [
            "-File", str(dialog.SCRIPT), "-Mode", "Enable",
            "-ComputerIP", NETWORK.address, "-PhoneIP", PHONE.address,
            "-PhoneID", PHONE.node_id, "-ComputerID", NETWORK.node_id])
        self.assertNotIn(PHONE.name, command)
        self.run.assert_called_once()

    def test_reject_invalid_and_unlisted_nodes_before_elevation(self):
        for change in (dict(node_id="n12345678CNTRL -Mode Disable"),
                       dict(node_id=NETWORK.node_id), dict(address=NETWORK.address),
                       dict(address="100.72.3.6;whoami"), dict(address="192.168.1.12")):
            phone = replace(PHONE, **change)
            with self.subTest(change=change):
                self.assertTrue(dialog._change(replace(NETWORK, phones=(phone,)), phone)[1])
        self.assertTrue(dialog._change(replace(NETWORK, phones=()), PHONE)[1])
        self.assertTrue(dialog._change(replace(NETWORK, node_id="'"), PHONE)[1])
        self.elevate.assert_not_called()

    def test_disable_is_available_without_tailscale(self):
        self.discover.side_effect = RuntimeError("电脑未连接。")
        self.assertEqual(dialog._load(), (ACTIVE, None, "电脑未连接。"))
        self.status(OFF)
        self.assertEqual(dialog._change(None, None), (OFF, ""))
        command = self.elevate.call_args.args[0]
        self.assertEqual(command[command.index("-Mode"):], ["-Mode", "Disable"])
        self.discover.assert_called_once()

    def test_mismatch_nonzero_cancel_and_unconfirmed_state(self):
        for state in (OFF, replace(ACTIVE, phone=OTHER.address),
                      replace(ACTIVE, computer="100.72.3.20")):
            self.status(state)
            actual, error = dialog._change(NETWORK, PHONE)
            self.assertEqual(actual, state)
            self.assertIn("不符", error)
        self.status(ACTIVE)
        self.assertIn("不符", dialog._change(None, None)[1])
        self.elevate.return_value = 1
        self.assertIn("未完成", dialog._change(NETWORK, PHONE)[1])
        self.elevate.side_effect = RuntimeError("已取消管理员授权。")
        self.assertEqual(dialog._change(None, None), (ACTIVE, "已取消管理员授权。"))
        self.run.side_effect = subprocess.TimeoutExpired("mock", 20)
        actual, error = dialog._change(None, None)
        self.assertIsNone(actual)
        self.assertIn("无法读取", error)


class ElevationTests(unittest.TestCase):
    def test_hidden_runas_waits_and_releases_process_handle(self):
        library = self.enterContext(patch.object(ct, "WinDLL")).return_value
        ole = self.enterContext(patch.object(ct, "OleDLL")).return_value
        command = [r"C:\Windows\powershell.exe", "-File", r"C:\测试 目录\Remote-Stream.ps1",
                   "-Mode", "Disable"]

        def launch(pointer):
            info = pointer._obj
            self.assertEqual(info.lpVerb, "runas")
            self.assertEqual(info.lpFile, command[0])
            self.assertEqual(info.lpParameters, subprocess.list2cmdline(command[1:]))
            self.assertEqual(info.nShow, 0)
            info.hProcess = 0x123456781234
            return True

        def exit_code(handle, code):
            self.assertEqual(handle.value, 0x123456781234)
            code._obj.value = 7
            return True

        library.ShellExecuteExW.side_effect = launch
        library.WaitForSingleObject.return_value = 0
        library.GetExitCodeProcess.side_effect = exit_code
        self.assertEqual(dialog._runas(command), 7)
        library.CloseHandle.assert_called_once()
        ole.CoUninitialize.assert_called_once()
        library.ShellExecuteExW.side_effect = None
        library.ShellExecuteExW.return_value = False
        with patch.object(ct, "get_last_error", return_value=1223), self.assertRaisesRegex(RuntimeError, "取消"):
            dialog._runas(command)
        library.CloseHandle.assert_called_once()
        library.ShellExecuteExW.side_effect = launch
        library.WaitForSingleObject.return_value = 258
        with self.assertRaisesRegex(RuntimeError, "仍在运行"):
            dialog._runas(command)
        self.assertEqual(library.CloseHandle.call_count, 2)


class DialogTests(unittest.TestCase):
    def setUp(self):
        self.ui = object.__new__(dialog._Dialog)
        for field in ("window", "summary", "address", "choice", "note", "refresh", "done",
                      "enable", "disable"):
            setattr(self.ui, field, Mock())
        self.ui.timer = None
        self.ui.saving = False
        self.confirm = self.enterContext(patch.object(dialog.messagebox, "askyesno"))
        self.change = self.enterContext(patch.object(dialog, "_change", return_value=(ACTIVE, "")))
        self.worker = self.enterContext(patch.object(dialog.threading, "Thread"))
        self.worker.side_effect = lambda target, **_: SimpleNamespace(start=target)

    def test_selection_confirmation_and_asynchronous_update(self):
        self.ui.choice.current.return_value = -1
        self.ui._show(OFF, NETWORK, "")
        self.ui.enable.config.assert_called_with(text="启用异地串流", state="disabled")
        self.assertIn("离线", self.ui.choice.config.call_args.kwargs["values"][1])
        self.ui.choice.current.return_value = 1
        self.ui._buttons()
        self.ui.enable.config.assert_called_with(text="启用异地串流", state="normal")
        self.confirm.return_value = False
        self.ui.confirm(True)
        self.assertIn(PHONE.address, self.confirm.call_args.args[1])
        self.change.assert_not_called()
        self.confirm.return_value = True
        self.ui.confirm(True)
        self.ui.confirm(True)
        self.ui.close()
        self.ui.window.destroy.assert_not_called()
        self.change.assert_called_once_with(NETWORK, PHONE)
        self.assertEqual(self.ui.status, OFF)
        self.ui.window.after.call_args.args[1]()
        self.assertEqual(self.ui.status, ACTIVE)
        self.assertFalse(self.ui.saving)
        self.ui.choice.current.return_value = 0
        self.confirm.return_value = False
        self.ui.confirm(True)
        self.assertIn(OTHER.address, self.confirm.call_args.args[1])
        self.assertIn(PHONE.address, self.confirm.call_args.args[1])

    def test_discovery_error_preserves_disable_and_prevents_enable(self):
        self.ui._show(ACTIVE, None, "未安装 Tailscale")
        self.ui.disable.config.assert_called_with(state="normal")
        self.ui.enable.config.assert_called_with(text="更新授权", state="disabled")
        self.ui.confirm(True)
        self.change.assert_not_called()
        self.confirm.return_value = True
        self.ui.confirm(False)
        self.change.assert_called_once_with(None, None)

    def test_changed_computer_or_removed_phone_warns_before_replacement(self):
        self.ui.choice.current.return_value = 0
        self.ui._show(ACTIVE, replace(NETWORK, address="100.72.3.8"), "")
        self.assertIn("地址已变更", self.ui.note.config.call_args.kwargs["text"])
        self.ui._show(ACTIVE, replace(NETWORK, phones=(OTHER,)), "")
        self.assertIn("不在设备列表", self.ui.note.config.call_args.kwargs["text"])
        self.ui.disable.config.assert_called_with(state="normal")
        self.change.assert_not_called()

    def test_close_during_read_only_refresh_cancels_ui_timer(self):
        with patch.object(dialog, "_load", return_value=(OFF, NETWORK, "")):
            self.ui.load()
        self.ui.close()
        self.ui.window.after_cancel.assert_called_once_with(self.ui.timer)
        self.ui.window.destroy.assert_called_once()
        self.change.assert_not_called()


if __name__ == "__main__":
    unittest.main()
