"""Test passive path classification with local fixtures only."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import remote_path
import tailnet


ON = SimpleNamespace(enabled=True, computer="100.80.2.10", phone="100.80.2.11")
OFF = SimpleNamespace(enabled=False)


def data(**changes):
    me = dict(ID="nComputerCNTRL", NodeID=1, UserID=20, TailscaleIPs=[ON.computer], OS="windows",
              InNetworkMap=True, Online=True)
    peer = dict(me, ID="nTelephoneCNTRL", NodeID=2, TailscaleIPs=[ON.phone], OS="android",
                Active=True, CurAddr="", PeerRelay="", Relay="ams", TxBytes=1000)
    peer.update(changes)
    return dict(Self=me, Peer={"test": peer}, TailscaleIPs=[ON.computer],
                TUN=True, BackendState="Running", HaveNodeKey=True)


class PathTests(unittest.TestCase):
    def setUp(self):
        self.run = self.enterContext(patch.object(remote_path.subprocess, "run"))
        self.clock = self.enterContext(patch.object(remote_path.time, "monotonic", return_value=1))
        self.exe = Path("test-programs/Tailscale/tailscale.exe")
        self.enterContext(patch.object(tailnet, "_executable", return_value=self.exe))
        self.monitor = remote_path.PathMonitor()

    def sample(self, **changes):
        self.run.return_value.stdout = json.dumps(data(**changes)).encode()
        return self.monitor.sample(ON)

    def test_priority_active_flags_and_throttling(self):
        for changes, kind in ((dict(CurAddr="192.0.2.4:8"), "direct"),
                              (dict(PeerRelay="peer:123:3"), "peer-relay"),
                              (dict(CurAddr="192.0.2.4:8", PeerRelay="peer"), "direct"),
                              (dict(), "derp"), (dict(Relay=""), "unknown"),
                              (dict(Active=False, CurAddr="192.0.2.4:8"), "idle"),
                              (dict(Active=False, Online=False), "offline"),
                              (dict(Online=False, CurAddr="192.0.2.4:8"), "direct"),
                              (dict(Active=1), "unknown"), (dict(CurAddr=[]), "unknown")):
            with self.subTest(changes=changes):
                reading = self.sample(**changes)
                self.assertEqual(reading.kind, kind)
                self.assertNotIn("192.0.2.4", reading.label())
                if kind in ("idle", "offline", "unknown"):
                    self.assertGreaterEqual(reading.interval, 10)
        args, options = self.run.call_args
        self.assertEqual(args[0], [str(self.exe), "status", "--json"])
        self.assertTrue(options["creationflags"] & 0x08000000)
        self.assertGreater(options["timeout"], 0)

    def test_unauthorized_or_ambiguous_peers_never_produce_stats(self):
        self.assertEqual(self.monitor.sample(OFF).kind, "disabled")
        self.assertEqual(self.monitor.sample(None).kind, "unknown")
        self.run.assert_not_called()
        for change in (dict(UserID=50), dict(OS="ios"), dict(Shared=True), dict(Expired=True),
                       dict(TailscaleIPs=["100.80.2.12"])):
            self.assertEqual(self.sample(**change).kind, "unknown")
        duplicate = data()
        duplicate["Peer"]["other"] = dict(duplicate["Peer"]["test"], ID="nAnotherIdCNTRL")
        self.run.return_value.stdout = json.dumps(duplicate).encode()
        self.assertEqual(self.monitor.sample(ON).kind, "unknown")

    def test_original_identity_is_pinned_across_read_failures(self):
        self.assertEqual(self.sample().kind, "derp")
        self.run.side_effect = OSError("private data")
        self.assertEqual(self.monitor.sample(ON).kind, "unknown")
        self.run.side_effect = None
        self.assertEqual(self.sample(ID="nAlternateCNTRL").kind, "unknown")
        other = data()
        other["Self"]["ID"] = "nDifferentPCCNTRL"
        self.run.return_value.stdout = json.dumps(other).encode()
        self.assertEqual(self.monitor.sample(ON).kind, "unknown")
        self.monitor.sample(OFF)
        self.assertEqual(self.sample(ID="nAlternateCNTRL").kind, "derp")

    def test_explicit_selection_rejects_reused_id_on_first_read(self):
        snap = tailnet._snapshot(data())
        self.run.return_value.stdout = json.dumps(data(ID="nAlternateCNTRL")).encode()
        self.assertEqual(self.monitor.sample(ON, snap, snap.phones[0]).kind, "unknown")
        self.run.return_value.stdout = json.dumps(data(Active=False, Online=False)).encode()
        self.assertEqual(self.monitor.sample(ON, snap, snap.phones[0]).kind, "offline")

    def test_decimal_mbps_reset_idle_invalid_counter_and_long_gap(self):
        self.assertIsNone(self.sample().tx_mbps)
        self.clock.return_value = 3
        reading = self.sample(TxBytes=2_501_000)
        self.assertEqual(reading.tx_mbps, 10)
        self.assertIn("10.00 Mbps", reading.label())
        for when, changes in ((5, dict(TxBytes=1)), (6, dict(TxBytes=True)), (8, {}),
                              (10, dict(Active=False)), (12, {}), (500, dict(TxBytes=4000000))):
            self.clock.return_value = when
            self.assertIsNone(self.sample(**changes).tx_mbps)


if __name__ == "__main__":
    unittest.main()
