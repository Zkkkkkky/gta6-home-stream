"""Synthetic IP Helper snapshots only. No sockets, requests or authorizations."""
import ctypes as ct
from ipaddress import IPv4Address
from pathlib import Path
import socket
import struct
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import pairing_watch as watch


PHONE = "192.168.1.21"
OTHER = "192.168.1.22"
FIRST = {"name": "phone", "address": PHONE, "id": "abcd"}
SECOND = {"name": "other", "address": OTHER, "id": "1234"}


def tcp(state, peer=PHONE, *, port=47989, local="192.168.1.52"):
    return struct.pack("=I4sI4sI", state, IPv4Address(local).packed, socket.htons(port),
                       IPv4Address(peer).packed, socket.htons(50123))


LISTENER = tcp(2, "0.0.0.0", local="0.0.0.0")


def table(*rows):
    return ct.create_string_buffer(struct.pack("=I", len(rows)) + b"".join(rows))


class PairingWatchTests(unittest.TestCase):
    def setUp(self):
        self.watch = watch.PairingWatch()

    def poll(self, at, *rows, requests=(FIRST,), listener=LISTENER):
        cells = (listener, *rows) if listener else rows
        with patch.object(watch, "_tcp_snapshot", return_value=watch._decode(table(*cells))), \
                patch.object(watch, "monotonic", return_value=at):
            return self.watch.stale(list(requests))

    def test_table_layout_and_port_filter(self):
        listening, active = watch._decode(table(LISTENER, tcp(5), tcp(5, OTHER, port=47984)))
        self.assertEqual(listening, {IPv4Address("0.0.0.0")})
        self.assertEqual(active, {IPv4Address(PHONE)})
        with self.assertRaises(ValueError):
            watch._decode(ct.create_string_buffer(struct.pack("=I", 10)))
        with self.assertRaises(ValueError):
            watch._decode(table(LISTENER, tcp(5, "0.0.0.0")))

    def test_no_connections_and_three_second_boundary(self):
        self.assertEqual(self.poll(1), [])
        self.assertEqual(self.poll(3.999), [])
        self.assertEqual(self.poll(4), [FIRST])

    def test_close_wait_and_old_time_wait(self):
        self.assertEqual(self.poll(1, tcp(8), tcp(11)), [])
        self.assertEqual(self.poll(4, tcp(8), tcp(11), tcp(1)), [FIRST])

    def test_active_or_uncertain_connection_resets_timer(self):
        for state in (3, 4, 5, 6, 7, 9, 10, 12, 999):
            with self.subTest(state=state):
                self.watch = watch.PairingWatch()
                self.poll(1)
                self.assertEqual(self.poll(4, tcp(8), tcp(state)), [])
                self.assertEqual(self.poll(8), [])
                self.assertEqual(self.poll(11), [FIRST])

    def test_missing_listener_and_wrong_interface(self):
        self.poll(1)
        self.assertEqual(self.poll(4, listener=None), [])
        self.assertEqual(self.poll(7), [])
        self.assertEqual(self.poll(10, listener=tcp(2, local="127.0.0.1")), [])
        self.assertEqual(self.poll(14), [])

    def test_duplicate_source_resets_only_that_source(self):
        self.poll(1, requests=(FIRST, SECOND))
        duplicate = dict(FIRST, id="abcd2")
        self.assertEqual(self.poll(4, requests=(FIRST, SECOND, duplicate)), [SECOND])
        self.assertEqual(self.poll(9, requests=(FIRST, SECOND)), [SECOND])
        self.assertEqual(self.poll(12, tcp(5, OTHER), requests=(FIRST, SECOND)), [FIRST])

    def test_new_request_id_or_peer_and_empty_poll_restart_grace(self):
        self.poll(1)
        replacement = dict(FIRST, id="def")
        self.assertEqual(self.poll(5, requests=(replacement,)), [])
        moved = dict(replacement, address=OTHER)
        self.assertEqual(self.poll(9, requests=(moved,)), [])
        self.assertEqual(self.watch.stale([]), [])
        self.assertEqual(self.poll(14, requests=(moved,)), [])
        self.assertEqual(self.poll(17, requests=(moved,)), [moved])

    def test_invalid_addresses_and_ids_reject_sample(self):
        for bad in ({}, dict(SECOND, address="0.0.0.0"), dict(SECOND, address="unknown"),
                    dict(SECOND, address="::1"), dict(SECOND, id=None), dict(SECOND, id=FIRST["id"])):
            with self.subTest(bad=bad):
                self.watch = watch.PairingWatch()
                self.poll(1)
                self.assertEqual(self.poll(5, requests=(FIRST, bad)), [])
                self.assertEqual(self.poll(9), [])

    def test_query_failure_resets_timer(self):
        self.poll(1)
        with patch.object(watch, "_tcp_snapshot", side_effect=OSError("query failed")):
            self.assertEqual(self.watch.stale([FIRST]), [])
        self.assertEqual(self.poll(9), [])
        self.assertEqual(self.poll(12), [FIRST])


if __name__ == "__main__":
    unittest.main()
