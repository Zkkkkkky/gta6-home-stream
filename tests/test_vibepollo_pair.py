"""Offline PIN approval tests using synthetic TCP snapshots and management replies."""
from ipaddress import IPv4Address
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, call, patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import vibepollo_pair as pair


ANY = IPv4Address("0.0.0.0")
PHONE = IPv4Address("192.168.1.11")
OTHER = IPv4Address("192.168.1.15")
LOCAL = IPv4Address("127.0.0.1")
SUFFIX = "012345abcdef"
NAME = "GTA6 Phone " + SUFFIX
OLD = {"uuid": "dde81118-2ca2-460c-bd61-42b69cac4314", "name": "Old", "perm": 0xffffffff}
NEW = {"uuid": "89a45855-a140-4788-a048-36af33689445", "name": NAME, "perm": 0xffffffff,
       "allow_client_commands": True, "allow_sleep": True}
LIMITED = {**NEW, "perm": 0x07001f00, "allow_client_commands": False, "allow_sleep": False}
ACCEPT = {"status": True}


def devices(*rows):
    return {"named_certs": list(rows)}


class VibepolloPairTests(unittest.TestCase):
    def setUp(self):
        self.tcp = self.enterContext(patch.object(pair.pairing_watch, "_tcp_snapshot",
                                                  return_value=({ANY}, {PHONE})))
        self.sleep = self.enterContext(patch.object(pair.time, "sleep"))
        self.enterContext(patch.object(pair.secrets, "token_hex", return_value=SUFFIX))

    def test_unique_new_phone_only_after_explicit_approval_and_final_handshake(self):
        api = Mock(side_effect=[devices(OLD), ACCEPT, devices(OLD), devices(dict(OLD, online=True), NEW),
                                ACCEPT, devices(LIMITED, OLD)])
        pair.pair(api, "0123")
        self.assertEqual(api.call_args_list, [
            call("clients/list"), call("pin", {"pin": "0123", "name": NAME}),
            call("clients/list"), call("clients/list"),
            call("clients/update", LIMITED), call("clients/list")])
        self.sleep.assert_called_once()

    def test_empty_baseline_and_local_test_path(self):
        self.tcp.return_value = ({LOCAL}, {LOCAL})
        name = "GTA6 Local " + SUFFIX
        api = Mock(side_effect=[devices(), ACCEPT, devices(dict(NEW, name=name)), ACCEPT,
                                devices(dict(LIMITED, name=name))])
        pair.pair(api, "1234", loopback=True)
        self.assertEqual(api.call_args_list[3], call("clients/update", dict(LIMITED, name=name)))

    def test_strict_pin_and_no_automatic_approval(self):
        api = Mock()
        for pin in (1234, None, "１２３４", " 1234", "123", "12345", "1234\n"):
            with self.subTest(pin=pin), self.assertRaises(ValueError):
                pair.pair(api, pin)
        self.tcp.assert_not_called()
        with pair._pairing, self.assertRaises(RuntimeError):
            pair.pair(api, "1234")
        api.assert_not_called()

    def test_reject_missing_ambiguous_or_non_lan_sources(self):
        api = Mock()
        for listeners, peers in [
                ({ANY}, set()), (set(), {PHONE}), ({LOCAL}, {PHONE}), ({ANY}, {PHONE, OTHER}),
                ({ANY}, {LOCAL}), ({ANY}, {PHONE, LOCAL}), ({ANY}, {IPv4Address("100.88.4.2")}),
                ({ANY}, {IPv4Address("192.168.1.0")}), ({ANY}, {IPv4Address("192.168.1.255")})]:
            self.tcp.return_value = listeners, peers
            with self.subTest(peers=peers), self.assertRaises(RuntimeError):
                pair.pair(api, "1234")
        self.tcp.return_value = {ANY}, {PHONE}
        with self.assertRaises(RuntimeError):
            pair.pair(api, "1234", loopback=True)
        self.tcp.side_effect = OSError("not available")
        with self.assertRaises(RuntimeError):
            pair.pair(api, "1234")
        api.assert_not_called()

    def test_changed_source_or_unreliable_baseline_prevents_pin_submission(self):
        for baseline in ({}, devices(OLD, OLD), devices(NEW), devices(dict(OLD, uuid="bad")),
                         devices(dict(OLD, uuid=OLD["uuid"].upper()), OLD), devices(OLD)):
            api = Mock(return_value=baseline)
            self.tcp.side_effect = [({ANY}, {PHONE}), ({ANY}, {OTHER})]
            with self.subTest(baseline=baseline), self.assertRaises(RuntimeError):
                pair.pair(api, "1234")
            api.assert_called_once_with("clients/list")

    def test_rejected_pin_or_uncertain_response_never_replayed_or_echoed(self):
        for response in ({"status": False}, {}, None, OSError("code 4242"), {"status": "true"}):
            api = Mock(side_effect=[devices(), response])
            with self.subTest(response=response), self.assertRaises(RuntimeError) as caught:
                pair.pair(api, "4242")
            self.assertNotIn("4242", str(caught.exception))
            self.assertEqual(api.call_count, 2)

    def test_never_update_existing_reused_or_ambiguous_identity(self):
        other = dict(NEW, uuid="afdfc120-9a44-4bd9-a0e1-6adb90859ddb", name="different")
        for current in (devices(dict(OLD, name=NAME)), devices(NEW), devices(OLD, other),
                        devices(OLD, NEW, other), devices(OLD, NEW, NEW),
                        devices(dict(OLD, perm=0), NEW), OSError("network")):
            api = Mock(side_effect=[devices(OLD), ACCEPT, current])
            with self.subTest(current=current), self.assertRaisesRegex(RuntimeError, "已配对设备"):
                pair.pair(api, "1234")
            self.assertEqual([c.args[0] for c in api.call_args_list], ["clients/list", "pin", "clients/list"])

    def test_timeout_after_pin_does_not_delete_or_change_any_client(self):
        api = Mock(side_effect=lambda path, *args: ACCEPT if path == "pin" else devices(OLD))
        with self.assertRaisesRegex(RuntimeError, "未确认"):
            pair.pair(api, "1234")
        self.assertEqual(sum(c.args[0] == "pin" for c in api.call_args_list), 1)
        self.assertLess(api.call_count, 100)
        self.assertEqual({c.args[0] for c in api.call_args_list}, {"clients/list", "pin"})

    def test_update_and_readback_must_confirm_exact_permission_set(self):
        for saved in [dict(LIMITED, perm=0xffffffff), dict(LIMITED, perm=0x07001f01),
                      dict(LIMITED, allow_sleep=True), dict(LIMITED, allow_client_commands=True),
                      dict(LIMITED, allow_sleep=0), dict(LIMITED, name="different"),
                      dict(LIMITED, uuid="fd8cfec2-c557-438f-bc0f-74f92d47570d"), NEW]:
            api = Mock(side_effect=[devices(OLD), ACCEPT, devices(OLD, NEW), ACCEPT, devices(OLD, saved)])
            with self.subTest(saved=saved), self.assertRaisesRegex(RuntimeError, "已配对设备"):
                pair.pair(api, "1234")
            self.assertEqual(api.call_args_list[3:], [call("clients/update", LIMITED), call("clients/list")])
        for result in ({"status": False}, OSError("connection lost")):
            api = Mock(side_effect=[devices(OLD), ACCEPT, devices(OLD, NEW), result])
            with self.assertRaisesRegex(RuntimeError, "已配对设备"):
                pair.pair(api, "1234")
            self.assertEqual(api.call_count, 4)


if __name__ == "__main__":
    unittest.main()
