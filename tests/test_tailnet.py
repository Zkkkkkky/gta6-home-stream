"""Synthetic Tailscale status checks. These tests never run a client or open a socket."""
from dataclasses import FrozenInstanceError
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import tailnet


def node(n=2, **changes):
    return {
        "ID": f"n{n:011d}CNTRL", "NodeID": n, "UserID": 1234, "InNetworkMap": True,
        "OS": "android", "Online": False, "HostName": f"phone-{n}",
        "TailscaleIPs": [f"100.90.20.{n}", f"fd7a:115c:a1e0::{n}"],
        "KeyExpiry": "2999-10-01T09:30:00.123456789+08:00", **changes,
    }


def status(*peers):
    local = node(1, OS="windows", Online=True)
    return {
        "BackendState": "Running", "TUN": True, "HaveNodeKey": True, "Self": local,
        "TailscaleIPs": list(local["TailscaleIPs"]),
        "Peer": {str(index): peer for index, peer in enumerate(peers)},
    }


class TailnetTests(unittest.TestCase):
    def setUp(self):
        self.exe = Path("mock-program-files/Tailscale/tailscale.exe")
        self.where = self.enterContext(patch.object(tailnet, "_executable", return_value=self.exe))
        self.run = self.enterContext(patch.object(tailnet.subprocess, "run"))

    def read(self, data):
        self.run.return_value.stdout = json.dumps(data).encode("utf-8")
        return tailnet.discover()

    def test_immutable_offline_and_online_phones_and_hidden_cli(self):
        data = status(node(), node(3, Online=True, HostName="手机"))
        result = self.read(data)
        self.assertEqual(result.address, "100.90.20.1")
        self.assertEqual(result.node_id, data["Self"]["ID"])
        self.assertEqual(result.phones, (
            tailnet.Phone("100.90.20.3", node(3)["ID"], "手机", True),
            tailnet.Phone("100.90.20.2", node()["ID"], "phone-2", False),
        ))
        with self.assertRaises(FrozenInstanceError):
            result.address = "100.90.20.4"
        with self.assertRaises(FrozenInstanceError):
            result.phones[0].online = False
        args, kwargs = self.run.call_args
        self.assertEqual(args, ([str(self.exe), "status", "--json"],))
        self.assertEqual(kwargs["cwd"], self.exe.parent)
        self.assertTrue(kwargs["check"])
        self.assertTrue(0 < kwargs["timeout"] <= 10)
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
        self.assertFalse(kwargs.get("shell", False))
        self.assertTrue(kwargs["creationflags"] & 0x08000000)

    def test_excludes_shared_tagged_other_accounts_and_non_android(self):
        for changes in (dict(UserID=5678), dict(ShareeNode=True), dict(Shared=True),
                        dict(AltSharerUserID=5678), dict(Tags=["tag:home"]), dict(OS="linux"),
                        dict(OS="iOS"), dict(InNetworkMap=False), dict(Online="false")):
            with self.subTest(changes=changes):
                result = self.read(status(node(**changes), node(3)))
                self.assertEqual([p.node_id for p in result.phones], [node(3)["ID"]])

    def test_never_exposes_invalid_hostname_as_ui_text(self):
        for name in (None, "", " \t ", "fake\nhost", "\u202ehello"):
            with self.subTest(name=name):
                self.assertEqual(self.read(status(node(HostName=name))).phones[0].name, "Android 手机")

    def test_expiry_uses_timestamp_and_control_state(self):
        phone = node()
        del phone["KeyExpiry"]
        self.assertEqual(len(self.read(status(phone)).phones), 1)
        for change in (dict(Expired=True), dict(Expired=0), dict(KeyExpiry=None),
                       dict(KeyExpiry="2000-01-01T00:00:00Z"), dict(KeyExpiry="2999-02-30T01:00:00Z"),
                       dict(KeyExpiry="2999-01-01T00:00:00"), dict(KeyExpiry="not-a-date")):
            with self.subTest(change=change):
                self.assertFalse(self.read(status(node(**change))).phones)
                data = status()
                data["Self"].update(change)
                with self.assertRaises(RuntimeError):
                    self.read(data)

    def test_machine_and_account_identifiers_are_strict(self):
        for key, invalid in (("ID", [None, 2, "", "../host", "n1234CNTRL", "n12345678900CNTRL\n"]),
                             ("UserID", [None, "1234", True, 0, -1, 1234.0, 2**63]),
                             ("NodeID", [None, "2", False, 0, -3, 2.0, 2**63])):
            for value in invalid:
                with self.subTest(key=key, invalid=value):
                    self.assertFalse(self.read(status(node(**{key: value}))).phones)
                    data = status(node())
                    data["Self"][key] = value
                    with self.assertRaises(RuntimeError):
                        self.read(data)

    def test_reserved_foreign_and_malformed_ipv4(self):
        for addresses in ([], None, "100.90.20.2", [123], ["::1"], ["::ffff:100.90.20.2"],
                          ["100.90.20.2", "100.90.20.3"], ["100.90.020.2"], ["100.90.20.2/32"],
                          ["100.64.0.0"], ["100.127.255.255"], ["100.100.100.100"], ["100.100.0.12"],
                          ["100.100.100.42"], ["100.101.102.103"], ["100.115.92.30"], ["100.115.93.1"],
                          ["100.63.255.254"], ["100.128.0.1"], ["192.168.1.1"], ["127.0.0.1"]):
            with self.subTest(addresses=addresses):
                self.assertFalse(self.read(status(node(TailscaleIPs=addresses))).phones)
                data = status()
                data["TailscaleIPs"] = data["Self"]["TailscaleIPs"] = addresses
                with self.assertRaises(RuntimeError):
                    self.read(data)

    def test_saved_identity_reuses_the_same_address_and_id_rules(self):
        valid = node()["ID"]
        self.assertTrue(tailnet.valid_identity("100.90.20.2", valid))
        for malformed in (None, 12, {}, [], "", "node;bad", "100.100.0.1", "100.101.102.103"):
            self.assertFalse(tailnet.valid_identity(malformed, valid))
            self.assertFalse(tailnet.valid_identity("100.90.20.2", malformed))

    def test_ambiguous_peers_and_conflicting_self_fail_closed(self):
        for field in ("ID", "NodeID", "TailscaleIPs"):
            with self.subTest(field=field):
                duplicate = node(3, OS="linux", UserID=5678, **{field: node()[field]})
                self.assertFalse(self.read(status(node(), duplicate)).phones)
                with self.assertRaises(RuntimeError):
                    self.read(status(node(**{field: node(1)[field]})))

    def test_rejects_incomplete_or_disconnected_host_status(self):
        for data in (None, {}, [], dict(status(), BackendState="NeedsLogin"),
                     dict(status(), Peer=None), dict(status(), HaveNodeKey=False),
                     dict(status(), TUN=False), dict(status(), Self=node(1)),
                     dict(status(), TailscaleIPs=["100.90.20.7"])):
            with self.subTest(data=data), self.assertRaises(RuntimeError):
                self.read(data)
        self.assertEqual(self.read(status()).phones, ())

    def test_cli_and_json_errors_do_not_leak_data(self):
        for error in (subprocess.TimeoutExpired("private", 6),
                      subprocess.CalledProcessError(1, "private"), OSError("private")):
            self.run.side_effect = error
            with self.assertRaises(RuntimeError) as failure:
                tailnet.discover()
            self.assertNotIn("private", str(failure.exception))
        self.run.side_effect = None
        self.run.return_value.stdout = b"private malformed output"
        with self.assertRaises(RuntimeError) as failure:
            tailnet.discover()
        self.assertNotIn("private", str(failure.exception))
        self.run.reset_mock()
        self.where.side_effect = FileNotFoundError
        with self.assertRaisesRegex(RuntimeError, "安装"):
            tailnet.discover()
        self.run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
