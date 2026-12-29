"""Synthetic netmaps only. No Tailscale, firewall, clipboard or GUI access."""
from contextlib import redirect_stdout, redirect_stderr
from dataclasses import replace
import io
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import remote_dialog
import remote_policy
import tailnet


PHONE = tailnet.Phone("100.76.33.41", "nTestMobileCNTRL", "展示名称", False)
PC = tailnet.Snapshot("100.76.33.16", "nTestComputerCNTRL", (PHONE,))
NEEDED = ("tcp:47984", "tcp:48010", "udp:47998", "udp:47999", "udp:48000")


def rule(proto, port, last=None, src=PHONE.address, dst=PC.address):
    return {"IPProto": [proto], "Srcs": [src + "/32"], "SrcCaps": None, "Caps": [],
            "Dsts": [{"Net": dst + "/32", "Ports": {"First": port, "Last": port if last is None else last}}]}


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.exe = Path("mock-system") / "tailscale.exe"
        self.enterContext(patch.object(tailnet, "_executable", return_value=self.exe))
        self.discover = self.enterContext(patch.object(tailnet, "discover", return_value=PC))
        self.run = self.enterContext(patch.object(remote_policy.subprocess, "run"))

    def check(self, data):
        self.run.return_value.stdout = json.dumps(data).encode()
        return remote_policy.check(PC, PHONE)

    def test_http_only_policy_yields_one_minimal_grant(self):
        missing = self.check({"PacketFilter": [rule(6, 443), rule(6, 8443)], "Peers": ["never-output"]})
        self.assertEqual(missing, NEEDED)
        command, options = self.run.call_args
        self.assertEqual(command[0], [str(self.exe), "debug", "netmap"])
        self.assertEqual(options["cwd"], self.exe.parent)
        self.assertTrue(options["creationflags"] & 0x08000000)
        self.assertEqual(options["stderr"], subprocess.DEVNULL)
        self.assertEqual(options["stdout"], subprocess.PIPE)
        self.assertTrue(options["check"])
        self.assertGreater(options["timeout"], 0)
        self.assertEqual(json.loads(remote_policy.grant(PC, PHONE, missing)), {
            "src": [PHONE.address], "dst": [PC.address], "ip": list(NEEDED)})

    def test_prefixes_port_ranges_protocols_case_and_multiple_destinations(self):
        tcp = rule(6, 47984)
        tcp["Srcs"] = ["fd00::/8", "100.76.33.0/24"]
        tcp["Dsts"] += rule(6, 48010)["Dsts"]
        udp = rule(17, 47998, 48000)
        udp["Dsts"][0]["Net"] = "100.64.0.0/10"
        data = json.loads(json.dumps({"PacketFilter": [tcp, udp]}).lower())
        self.assertEqual(self.check(data), ())
        wide = rule(6, 0, 65535)
        wide.update(IPProto=[1, 6, 17, 58], Srcs=["0.0.0.0/0"])
        self.assertEqual(self.check({"PacketFilter": [wide]}), ())

    def test_never_mix_devices_ports_or_protocols(self):
        missing = self.check({"PacketFilter": [
            rule(6, 47984), rule(6, 47998, 48000), rule(17, 48010),
            rule(17, 47999, 48000), rule(17, 47998, src="100.76.33.50"),
            rule(6, 48010, dst="100.76.33.51"), rule(6, 0, 65535, PC.address, PHONE.address),
        ]})
        self.assertEqual(missing, ("tcp:48010", "udp:47998"))
        self.assertEqual(json.loads(remote_policy.grant(PC, PHONE, missing))["ip"], list(missing))
        self.assertEqual(self.check({"PacketFilter": []}), NEEDED)

    def test_unknown_data_and_unresolved_capabilities_do_not_guess(self):
        for item in ({}, None, {"PacketFilter": None}, {"PacketFilter": {}},
                     {"PacketFilter": [{}]}, {"PacketFilter": [dict(rule(6, 47984), IPProto="tcp")]},
                     {"PacketFilter": [dict(rule(6, 47984), Srcs=["oops"])]},
                     {"PacketFilter": [rule(17, 5, 4)]}, {"PacketFilter": [rule(6, True)]},
                     {"PacketFilter": [dict(rule(6, 47984), SrcCaps=["cap"], Srcs=None)]},
                     {"PacketFilter": [dict(rule(6, 47984), UnknownCondition=True)]}):
            with self.subTest(item=item):
                self.assertIsNone(self.check(item))
        app = dict(rule(6, 47984), Dsts=None, Caps=[{"Cap": "app-only"}], IPProto=None)
        self.assertEqual(self.check({"PacketFilter": [app]}), NEEDED)

    def test_invalid_selection_cannot_disclose_or_expand_authorization(self):
        for network, phone in ((PC, replace(PHONE, address="*")), (replace(PC, address="*"), PHONE),
                               (replace(PC, phones=()), PHONE), (PC, None)):
            self.assertIsNone(remote_policy.check(network, phone))
            with self.assertRaises(ValueError):
                remote_policy.grant(network, phone, NEEDED)
        for blocked in (None, (), ("*",), ("tcp:47989",), ("tcp:47990",), ("tcp:48152",)):
            with self.assertRaises(ValueError):
                remote_policy.grant(PC, PHONE, blocked)
        self.run.assert_not_called()

    def test_changed_identity_removed_phone_and_changed_address_fail_closed(self):
        for changed in (replace(PC, phones=()), replace(PC, node_id="nOtherComputerCNTRL"),
                        replace(PC, address="100.76.33.88"),
                        replace(PC, phones=(replace(PHONE, node_id="nOtherMobileCNTRL"),)),
                        replace(PC, phones=(replace(PHONE, address="100.76.33.87"),))):
            with self.subTest(current=changed):
                self.discover.return_value = changed
                self.assertIsNone(self.check({"PacketFilter": []}))
        self.discover.side_effect = RuntimeError("unavailable")
        self.assertIsNone(self.check({"PacketFilter": []}))
        self.run.assert_not_called()

    def test_change_during_netmap_read_invalidates_result(self):
        self.discover.side_effect = [PC, replace(PC, phones=())]
        self.assertIsNone(self.check({"PacketFilter": []}))
        self.run.assert_called_once()

    def test_online_and_display_name_are_not_node_identity(self):
        online = replace(PHONE, online=True)
        self.discover.side_effect = [replace(PC, phones=(online,)),
                                     replace(PC, phones=(replace(PHONE, name="新名称"),))]
        self.assertEqual(self.check({"PacketFilter": []}), NEEDED)

    def test_failures_never_echo_map_or_diagnostics(self):
        screen = io.StringIO()
        with redirect_stdout(screen), redirect_stderr(screen):
            self.run.return_value.stdout = b"secret-invalid-netmap"
            self.assertIsNone(remote_policy.check(PC, PHONE))
            for exc in (subprocess.TimeoutExpired("mock", 6, output=b"secret"),
                        subprocess.CalledProcessError(1, "mock", output=b"secret"), OSError("secret")):
                self.run.side_effect = exc
                self.assertIsNone(remote_policy.check(PC, PHONE))
        self.assertEqual(screen.getvalue(), "")


class PolicyViewTests(unittest.TestCase):
    def setUp(self):
        self.view = object.__new__(remote_dialog._PolicyView)
        self.view.timer = self.view.selection = None
        for widget in ("body", "copy", "title", "help"):
            setattr(self.view, widget, Mock())
        self.check = self.enterContext(patch.object(remote_policy, "check"))
        threads = self.enterContext(patch.object(remote_dialog.threading, "Thread"))
        threads.side_effect = lambda target, **_: SimpleNamespace(start=target)

    def render(self, result):
        self.check.return_value = result
        self.view.check(PC, PHONE)
        self.finish()

    def finish(self):
        self.view.body.after.call_args.args[1]()  # debounce timer
        self.view.body.after.call_args.args[1]()  # collect result on UI thread

    def test_only_missing_ports_can_be_copied_and_refresh_clears_old_result(self):
        self.render(("tcp:47984",))
        self.assertIn("尚未放行", self.view.title.config.call_args.kwargs["text"])
        self.check.return_value = ("udp:47998",)
        self.view.copy_grant()
        self.view.body.clipboard_clear.assert_not_called()
        self.finish()
        self.assertEqual(self.check.call_count, 2)
        self.assertEqual(json.loads(self.view.body.clipboard_append.call_args.args[0]), {
            "src": [PHONE.address], "dst": [PC.address], "ip": ["udp:47998"]})
        self.render(None)
        self.assertIn("无法确认", self.view.title.config.call_args.kwargs["text"])
        self.view.copy_grant()
        self.render(())
        self.assertIn("已放行", self.view.title.config.call_args.kwargs["text"])
        self.view.copy_grant()
        self.view.body.clipboard_append.assert_called_once()

    def test_selection_change_cancels_pending_timer_and_discards_grant(self):
        self.view.check(PC, PHONE)
        self.view.check(PC, None)
        self.view.body.after_cancel.assert_called_once()
        self.check.assert_not_called()
        self.assertIsNone(self.view.selection)

    def test_copy_recheck_unknown_or_no_missing_ports_keeps_clipboard_untouched(self):
        for result in (None, ()):
            self.render(NEEDED)
            self.check.return_value = result
            self.view.copy_grant()
            self.finish()
            self.assertIsNone(self.view.selection)
            self.assertEqual(self.view.copy.config.call_args.kwargs["state"], "disabled")
            if result is None:
                self.assertIn("刷新", self.view.help.config.call_args.kwargs["text"])
        self.view.body.clipboard_clear.assert_not_called()
        self.view.body.clipboard_append.assert_not_called()

    def test_selection_change_during_copy_cancels_pending_clipboard_update(self):
        self.render(NEEDED)
        self.view.copy_grant()
        self.view.body.after.call_args.args[1]()  # A verified result awaits collection.
        timer = self.view.timer
        self.view.check(PC, None)
        self.view.body.after_cancel.assert_called_with(timer)
        self.assertIsNone(self.view.selection)
        self.view.body.clipboard_clear.assert_not_called()
        self.view.body.clipboard_append.assert_not_called()

    def test_switch_and_disable_confirmations_distinguish_windows_and_tailnet(self):
        ui = object.__new__(remote_dialog._Dialog)
        ui.timer = None
        ui.network = PC
        ui.window = Mock()
        ui.status = remote_dialog.Status(True, "100.76.33.80", PC.address)
        ui._selected = Mock(return_value=PHONE)
        with patch.object(remote_dialog.messagebox, "askyesno", return_value=False) as ask:
            for enable in (True, False):
                ui.confirm(enable)
                prompt = ask.call_args.args[1]
                self.assertIn("只更新本机防火墙", prompt)
                self.assertIn("Tailscale", prompt)
                self.assertIn("单独删除旧规则", prompt)


if __name__ == "__main__":
    unittest.main()
