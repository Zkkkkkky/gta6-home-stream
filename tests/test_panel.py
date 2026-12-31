"""Offline pairing UI and stale-request tests. No Tk windows, sockets or profile access."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
with patch.dict(os.environ, LOCALAPPDATA="mock-user", SystemRoot="mock-os"):
    import host
    import panel


PC = "192.168.1.10"
FIRST = {"id": "request-a", "address": "192.168.1.11", "name": "phone one"}
SECOND = {"id": "request-b", "address": "192.168.1.12", "name": "phone two"}
REPLACEMENT = dict(FIRST, id="replacement")


def widget(*args, **options):
    """Retain the options that Panel.process changes, without initializing Tcl."""
    item = Mock()
    item.options = options
    item.config.side_effect = options.update
    item.configure = item.config
    item.winfo_reqwidth.return_value = 120
    item.get.return_value = ""
    item.delete.side_effect = lambda *_: setattr(item.get, "return_value", "")
    return item


class SavedDeviceTests(unittest.TestCase):
    def test_backend_profiles_survive_relaunch_without_extra_apps(self):
        with TemporaryDirectory() as d, patch.object(host, "CONFIG", Path(d)):
            marker = Path(d) / "home-vibepollo"
            for enabled in (False, True, False):
                if enabled:
                    marker.write_text("2.18.9\n", encoding="ascii")
                elif marker.exists():
                    marker.unlink()
                host.write_config()
                data = json.loads((Path(d) / "apps.json").read_text("utf-8"))
                config = (Path(d) / "sunshine.conf").read_text("utf-8")
                self.assertEqual([a["name"] for a in data["apps"]], ["GTA6"])
                for setting in ("origin_web_ui_allowed = pc", "upnp = disabled",
                                "lan_encryption_mode = 2", "wan_encryption_mode = 2"):
                    self.assertIn(setting, config)
                if enabled:
                    self.assertEqual([line for line in config.splitlines() if line.startswith("gamepad =")],
                                     ["gamepad = vhf"])
                    self.assertIn("motion_as_ds4 = disabled", config)
                    self.assertIn("touchpad_as_ds4 = disabled", config)
                    self.assertNotIn("vigembus", config)
                    self.assertFalse(data["apps"][0]["allow-client-commands"])
                    self.assertEqual(set(data["removed-system-apps"]), {"monitor", "input"})
                    self.assertEqual(host.pending(), [])
                else:
                    self.assertIn("gamepad = x360", config)
                    self.assertNotIn("removed-system-apps", data)

    def test_counts_only_intact_records_and_never_writes_state(self):
        with TemporaryDirectory() as d, patch.object(host, "CONFIG", Path(d)):
            path = Path(d) / "sunshine_state.json"
            self.assertIsNone(host.saved_device_count())
            for payload, expected in [
                ({"root": {"named_devices": [{"uuid": "a"}, {"uuid": "b"}]}}, 2),
                ({"root": {"named_devices": []}}, 0),
                ({"root": {"named_devices": [{}]}}, None),
                ({"root": {}}, None),
            ]:
                raw = json.dumps(payload).encode("utf-8-sig")
                path.write_bytes(raw)
                self.assertEqual(host.saved_device_count(), expected)
                self.assertEqual(path.read_bytes(), raw)
            path.write_bytes(b"{")
            self.assertIsNone(host.saved_device_count())

    def test_diagnostics_distinguish_unavailable_from_empty(self):
        with TemporaryDirectory() as d, patch.object(host, "RUNTIME", Path(d)):
            path = Path(d) / "panel-status.json"
            panel.record_status(False, 0, 0, FileNotFoundError())
            self.assertIsNone(json.loads(path.read_text("utf8"))["paired"])
            panel.record_status(True, 0, 0)
            self.assertEqual(json.loads(path.read_text("utf8"))["paired"], 0)

    def test_missing_server_does_not_initialize_a_fresh_directory(self):
        with TemporaryDirectory() as d, patch.object(host, "BIN", Path(d) / "missing"), \
                patch.object(host, "home_ip", return_value=PC), patch.object(host, "running", return_value=False), \
                patch.object(host, "write_config") as write, patch.object(host.subprocess, "run", return_value=SimpleNamespace(returncode=0)):
            with self.assertRaises(FileNotFoundError) as error:
                host.start()
            self.assertEqual(Path(error.exception.filename), host.BIN / "sunshine.exe")
            write.assert_not_called()


class PanelTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.server = stack.enter_context(patch.object(panel, "host"))
        self.server.vibepollo.return_value = False
        self.server.home_ip.return_value = PC
        self.server.pending.return_value = []
        self.server.release_disconnected.side_effect = lambda watch, entries: entries
        self.server.api.return_value = {"named_certs": []}
        stack.enter_context(patch.object(panel, "tk", Frame=widget, Label=widget,
                                         Button=widget, Entry=widget))
        stack.enter_context(patch.object(panel, "ttk", Button=widget, Separator=widget))
        stack.enter_context(patch.object(panel.Panel, "refresh_profile"))
        stack.enter_context(patch.object(panel, "record_status"))
        # Run workers on this test thread. Call queued UI callbacks explicitly.
        workers = stack.enter_context(patch.object(panel, "threading"))
        workers.Thread.side_effect = lambda target, **kwargs: SimpleNamespace(start=target)
        self.root = Mock()
        self.root.winfo_screenwidth.return_value = 1280
        self.root.winfo_screenheight.return_value = 720
        self.root.winfo_reqwidth.return_value = 560
        self.root.winfo_reqheight.return_value = 480
        self.ui = panel.Panel(self.root, test=True)
        self.server.start.assert_not_called()

    def receive(self, *requests):
        self.ui.queue.put((PC, list(requests), []))
        self.ui.process()

    def test_vibepollo_pairing_needs_manual_submit(self):
        self.server.vibepollo.return_value = True
        self.receive()
        self.assertIn("Xbox / PS5 自动", self.ui.status.options["text"])
        self.assertIn("托盘", self.ui.request.options["text"])
        self.assertEqual(self.ui.accept.options["state"], "normal")
        self.ui.pin.get.return_value = "123"
        self.ui.approve()
        self.assertFalse(self.ui.pairing)
        self.server.pair.assert_not_called()

    def receive_error(self, error):
        self.root.after.reset_mock()
        self.ui.queue.put(error)
        self.ui.process()
        return [item.args[0] for item in self.root.after.call_args_list
                if item.args[1] == self.ui.retry_start]

    def test_disconnect_clears_code_and_retry_recovers(self):
        self.receive(FIRST)
        self.ui.pin.get.return_value = "0075"
        self.assertEqual(self.receive_error(ConnectionResetError("lost")), [2000])
        self.assertFalse(self.ui.online)
        self.assertEqual(self.ui.pin.get(), "")
        self.assertEqual(self.ui.accept.options["state"], "disabled")
        self.assertIn("自动重试", self.ui.note.options["text"])
        self.server.pending.return_value = [REPLACEMENT]
        self.ui.retry_start()
        self.ui.process()
        self.assertTrue(self.ui.online)
        self.assertEqual(self.ui.retries, 0)
        self.assertEqual(self.ui.note.options["text"], panel.DEFAULT_NOTE)
        self.assertEqual(self.ui.accept.options["state"], "normal")
        self.assertEqual(self.ui.requests, [REPLACEMENT])
        self.ui.retry_start()  # Late timer from a previous failure.
        self.server.start.assert_called_once_with()

    def test_offline_shows_saved_count_without_granting_management_access(self):
        self.server.saved_device_count.return_value = 3
        self.ui.queue.put((PC, [], [{"uuid": "old"}]))
        self.ui.process()
        self.receive_error(FileNotFoundError())
        self.assertIn("已保存 3 台", self.ui.devices.options["text"])
        self.assertEqual(self.ui.devices.options["state"], "disabled")
        self.assertFalse(self.ui.clients)
        with patch.object(panel.messagebox, "showinfo") as message:
            self.ui.manage()
            message.assert_not_called()
        self.server.saved_device_count.return_value = None
        self.receive_error(TimeoutError())
        self.assertEqual(self.ui.devices.options["text"], "设备未读取")
        self.receive()
        self.assertEqual(self.ui.devices.options["state"], "normal")
        self.assertEqual(self.ui.devices.options["text"], "已配对设备  0")

    def test_external_start_recovers_after_failed_retries(self):
        for _ in range(4):
            self.receive_error(FileNotFoundError())
        self.assertIn(call(6000, self.ui.wait_for_service), self.root.after.call_args_list)
        self.server.running.side_effect = [False, True]
        self.ui.wait_for_service()
        self.ui.process()
        self.server.start.assert_not_called()
        self.server.api.return_value = {"named_certs": [{"uuid": "original"}]}
        self.ui.wait_for_service()
        self.ui.process()
        self.ui.process()
        self.assertTrue(self.ui.online)
        self.assertEqual(self.ui.devices.options["text"], "已配对设备  1")
        self.ui.wait_for_service()
        self.server.start.assert_called_once_with()

    def test_retry_limit_manual_restart_and_permanent_errors(self):
        for delays in ([2000], [4000], [6000], []):
            self.assertEqual(self.receive_error(TimeoutError("offline")), delays)
        self.assertIn("重新连接", self.ui.note.options["text"])
        self.ui.restart()
        self.ui.retry_start()  # No concurrent starts while processing.
        self.server.start.assert_called_once_with()
        self.ui.process()
        self.assertTrue(self.ui.online)
        self.assertEqual(self.ui.retries, 0)
        self.assertEqual(self.receive_error(RuntimeError("invalid configuration")), [])
        self.assertIn("重新连接", self.ui.note.options["text"])

    def test_request_changes_clear_pin_unchanged_poll_preserves_typing(self):
        self.receive(FIRST)
        self.ui.pin.get.return_value = "00"
        self.receive(dict(FIRST))
        self.assertEqual(self.ui.pin.get(), "00")
        self.receive(REPLACEMENT)
        self.assertEqual(self.ui.pin.get(), "")
        self.ui.pin.get.return_value = "1234"
        self.receive()
        self.assertEqual(self.ui.pin.get(), "")
        self.assertEqual(self.ui.accept.options["state"], "disabled")
        self.assertIn("配对电脑", self.ui.note.options["text"])

    def test_multiple_requests_disable_button_and_enter(self):
        self.receive(FIRST, SECOND)
        self.assertEqual(self.ui.accept.options["state"], "disabled")
        self.ui.pin.get.return_value = "0123"
        self.ui.approve()
        self.server.pair.assert_not_called()
        self.receive(SECOND)
        self.assertEqual(self.ui.accept.options["state"], "normal")
        self.assertIn(SECOND["address"], self.ui.request.options["text"])
        self.assertEqual(self.ui.pin.get(), "")

    def test_single_request_approved_only_once_and_new_id_can_pair(self):
        self.receive(FIRST)
        self.ui.pin.get.return_value = "123"
        self.ui.approve()
        self.server.pair.assert_not_called()
        self.ui.pin.get.return_value = "0075"
        self.ui.approve()
        self.assertEqual(self.ui.pin.get(), "")
        self.assertEqual(self.ui.accept.options["state"], "disabled")
        self.ui.approve()
        self.ui.process()
        self.receive(FIRST)
        self.ui.approve()
        self.server.pair.assert_called_once_with("0075", FIRST["id"], "手机 · " + FIRST["address"])
        self.assertEqual(self.ui.accept.options["state"], "disabled")
        self.receive(REPLACEMENT)
        self.assertEqual(self.ui.accept.options["state"], "normal")

    def test_poll_skips_cleanup_while_confirming(self):
        self.receive(FIRST)
        self.ui.pairing = True
        self.ui.watch = Mock()
        self.server.pending.return_value = [FIRST]
        self.ui.poll()
        self.ui.process()
        self.server.release_disconnected.assert_not_called()
        self.ui.watch.stale.assert_called_once_with([])
        self.assertEqual(self.ui.accept.options["state"], "disabled")

    def test_path_uses_background_queue_and_refreshes_windows_authorization_sparingly(self):
        self.ui.path_monitor = Mock()
        self.ui.path_monitor.sample.return_value = panel.PathSample("peer-relay", 3.0)
        state = SimpleNamespace(enabled=True, phone="100.88.33.2", computer="100.88.33.1")
        with patch.object(panel, "_read_status", return_value=state) as read:
            self.ui.poll_path()
            self.assertNotIn("Peer Relay", self.ui.path_label.options["text"])
            self.ui.process()
            self.assertIn("Peer Relay", self.ui.path_label.options["text"])
            self.assertIn("3.00 Mbps", self.ui.path_label.options["text"])
            self.ui.poll_path()
            self.ui.process()
            read.assert_called_once()
        self.ui.path_monitor.sample.assert_called_with(state, None, None)
        self.assertIn(call(2000, self.ui.poll_path), self.root.after.call_args_list)

    def test_old_path_result_cannot_survive_auth_change(self):
        self.ui.path_monitor = Mock()
        self.ui.path_monitor.sample.return_value = panel.PathSample("direct", 3.0)
        with patch.object(panel, "_read_status", return_value=SimpleNamespace(enabled=False)), \
                patch.object(panel, "edit_remote", return_value=(None, None)):
            self.ui.poll_path()
            self.ui.remote_settings()
            self.ui.process()
            self.assertNotIn("直连", self.ui.path_label.options["text"])
            self.ui.process()
            self.assertIn("未启用", self.ui.path_label.options["text"])
            self.assertIn(call(90000, self.ui.poll_path), self.root.after.call_args_list)


class ReleaseDisconnectedTests(unittest.TestCase):
    def setUp(self):
        self.watch = Mock()
        self.pending = self.enterContext(patch.object(host, "pending"))
        self.api = self.enterContext(patch.object(host, "api"))

    def test_no_expiry_skips_recheck(self):
        self.watch.stale.return_value = []
        self.assertEqual(host.release_disconnected(self.watch, [FIRST]), [FIRST])
        self.pending.assert_not_called()
        self.api.assert_not_called()

    def test_recheck_rejects_changed_id_peer_missing_or_ambiguous_request(self):
        self.watch.stale.return_value = [FIRST]
        for current in ([], [REPLACEMENT], [dict(FIRST, address=SECOND["address"])],
                        [FIRST, REPLACEMENT]):
            with self.subTest(current=current):
                self.pending.return_value = current
                self.assertEqual(host.release_disconnected(self.watch, [FIRST]), current)
                self.api.assert_not_called()

    def test_missing_id_cannot_cancel(self):
        incomplete = dict(FIRST, id="")
        self.watch.stale.return_value = self.pending.return_value = [incomplete]
        self.assertEqual(host.release_disconnected(self.watch, [incomplete]), [incomplete])
        self.api.assert_not_called()

    def test_only_cancels_confirmed_expired_id_and_rechecks_next_candidate(self):
        initial = [FIRST, SECOND]
        refreshed = [dict(SECOND, id="new")]
        self.watch.stale.return_value = initial
        self.pending.side_effect = [initial, refreshed]
        self.assertEqual(host.release_disconnected(self.watch, initial), refreshed)
        self.assertEqual(self.pending.call_args_list, [call(), call()])
        self.api.assert_called_once_with("pin", {"pairing_id": FIRST["id"]}, method="DELETE")


if __name__ == "__main__":
    unittest.main()
