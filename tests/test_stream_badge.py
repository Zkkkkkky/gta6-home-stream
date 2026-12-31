"""Synthetic sockets, process handles, log fragments, clipboard-free mock windows."""
from io import BytesIO
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import remote_dialog
import remote_path
import display_identity
import stream_badge as badge


ROUTE = ("100.83.4.43", "100.83.4.44")
LAN = ("192.168.1.14", "192.168.1.15")
PID = 7891
PREFIX = b"[2026-01-01 20:10:40.123]: Info: "
VIRTUAL_PATH = r"\\?\DISPLAY#MTT1337#fixture#{00000000-0000-0000-0000-000000000001}"
PRIMARY = dict(name=r"\\.\DISPLAY1", path="physical", adapter="Physical", hardware="PCI",
               primary=True, x=0, y=0, width=3840, height=2160)
EXTENDED = dict(name=r"\\.\DISPLAY4", path=VIRTUAL_PATH, adapter="Virtual Display Driver",
                hardware=r"Root\MttVDD", primary=False, x=-1920, y=-120, width=1920, height=1080)


def sockets(route=ROUTE, start=23456):
    return {(*route, start): (PID, 5), (*route, start + 1): (0, 11)}


class SessionTests(unittest.TestCase):
    def test_rotating_host_log_stays_in_config(self):
        home = Path("fixture")
        stamp = "sunshine-20261230-200913-223.log"
        self.assertEqual(badge._log_path(home, stamp), home / "config/logs" / stamp)
        self.assertEqual(badge._log_path(home, "sunshine.log"), home / "config/sunshine.log")
        for invalid in ("", "../sunshine.log", "host.log", "logs/" + stamp, stamp + ".1"):
            with self.assertRaises(ValueError):
                badge._log_path(home, invalid)

    def setUp(self):
        self.media = self.enterContext(patch.object(badge, "_media_open", return_value=True))

    def test_requires_current_exchange_and_connection_not_old_socket_or_log(self):
        rows = sockets()
        session = badge._Session(PID, rows)
        self.assertIsNone(session.update(0, rows, ["connected"]))
        self.assertIsNone(session.update(1, rows | sockets(start=41000), []))
        self.assertIsNone(session.update(13, rows | sockets(start=41000), ["connected"]))
        self.assertIsNone(session.update(14, {(*ROUTE, 11221): (PID, 5)}, ["connected"]))
        self.media.assert_not_called()

    def test_disconnect_timeout_reconnect_and_udp_loss(self):
        session = badge._Session(PID, {})
        rows = sockets()
        self.assertEqual(session.update(1, rows, ["start", "connected"]), ROUTE)
        self.assertEqual(session.update(3, rows, []), ROUTE)
        self.assertIsNone(session.update(4, rows, ["stop"]))
        self.assertIsNone(session.update(5, rows, ["connected"]))
        self.assertEqual(session.update(6, rows | sockets(start=45678), ["connected"]), ROUTE)
        self.media.return_value = False
        self.assertIsNone(session.update(7, rows, []))
        self.media.return_value = True
        self.assertIsNone(session.update(8, rows, []))

    def test_ambiguous_connections_lan_multiple_sessions_and_wrong_owner(self):
        for rows, events in ((sockets() | sockets(LAN), ["connected"]),
                             (sockets(), ["multiple", "connected"]),
                             ({k: (PID + 5, 5) for k in sockets()}, ["connected"])):
            session = badge._Session(PID, {})
            self.assertIsNone(session.update(1, rows, events))
        self.assertFalse(badge._tailnet(LAN))
        self.assertFalse(badge._tailnet((ROUTE[0], LAN[1])))
        self.assertTrue(badge._tailnet(ROUTE))

    def test_fast_reconnect_needs_fresh_handshake(self):
        events = ["stop", "start", "connected"]
        for more, expected in (({}, None), (sockets(start=41000), ROUTE),
                               (sockets(start=41000) | sockets(LAN), None)):
            session = badge._Session(PID, {})
            self.assertEqual(session.update(1, sockets(), ["connected"]), ROUTE)
            self.assertEqual(session.update(2, sockets() | more, events), expected)

    def test_log_only_reads_new_complete_lines_and_stops_on_rotation(self):
        content = PREFIX + b"CLIENT CONNECTED\r\n"
        path = Mock()
        path.stat.return_value = SimpleNamespace(st_size=len(content), st_ino=14)
        log = badge._Log(path, len(content))
        self.assertEqual(log.events(), [])
        path.open.assert_not_called()

        def append(part):
            nonlocal content
            content += part
            path.stat.return_value.st_size = len(content)
            path.open.return_value = BytesIO(content)
            return log.events()

        self.assertEqual(append(PREFIX + b"CLIENT CONNECT"), [])
        self.assertEqual(append(b"ED\r\n"), ["connected"])
        self.assertEqual(append(PREFIX + b"CLIENT DISCONNECTED\n"), ["stop"])
        self.assertEqual(append(PREFIX + b"peer: Ping Timeout\n"), ["stop"])
        self.assertEqual(append(PREFIX + b"New streaming session started [active sessions: 2]\n"), ["multiple"])
        self.assertEqual(append(PREFIX + b"New streaming session started [active sessions: 1]\n"), ["start"])
        self.assertEqual(append(PREFIX + b"Launching CLIENT CONNECTED\n"), [])
        path.stat.return_value.st_ino = 15
        with self.assertRaises(OSError):
            log.events()


class TableTests(unittest.TestCase):
    def test_ipv4_listener_identity_and_media_ports(self):
        def ip(value):
            return int.from_bytes(bytes(map(int, value.split("."))), "little")

        tcp = [(2, 0, badge._port(port), 0, 0, PID) for port in (47984, 48010)]
        tcp.append((11, ip(ROUTE[0]), badge._port(48010), ip(ROUTE[1]), badge._port(44122), 0))
        udp = [(0, badge._port(port), PID) for port in (47998, 47999, 48000)]
        with patch.object(badge, "_table", side_effect=lambda read_tcp: tcp if read_tcp else udp):
            self.assertEqual(badge._tcp(), (PID, {(*ROUTE, 44122): (0, 11)}))
            self.assertTrue(badge._media_open(PID, ROUTE[0]))
            udp[0] = (0, badge._port(47998), PID + 10)
            self.assertFalse(badge._media_open(PID, ROUTE[0]))
            tcp.append((2, 0, badge._port(48010), 0, 0, PID + 10))
            with self.assertRaises(OSError):
                badge._tcp()


class DisplayTests(unittest.TestCase):
    def test_distinct_monitor_path_hardware_and_non_overlapping_bounds_required(self):
        match = display_identity.find_virtual_display
        self.assertEqual(match(VIRTUAL_PATH.lower(), [PRIMARY, EXTENDED]), EXTENDED)
        for rows in ([PRIMARY], [EXTENDED], [PRIMARY, EXTENDED, EXTENDED],
                     [PRIMARY, EXTENDED, dict(PRIMARY, name=EXTENDED["name"])],
                     [PRIMARY, EXTENDED, dict(PRIMARY, name="alias", primary=False, x=-1920)]):
            self.assertIsNone(match(VIRTUAL_PATH, rows))
        for change in (dict(primary=True), dict(path=VIRTUAL_PATH + "1"), dict(adapter="Physical"),
                       dict(hardware=r"Root\MttVDD2"), dict(x=-1919), dict(width=300), dict(height=200)):
            self.assertIsNone(match(VIRTUAL_PATH, [PRIMARY, dict(EXTENDED, **change)]), change)

    def test_mocked_windows_devices_match_monitor_by_name_not_order(self):
        user = Mock()
        rows = [PRIMARY, EXTENDED]
        user.SetThreadDpiAwarenessContext.return_value = 47

        def displays(dc, clip, visit, data):
            return all(visit(handle, dc, clip, data) for handle in (1, 0))

        def bounds(handle, info):
            row = rows[handle]
            out = info._obj
            out.name, out.flags = row["name"], int(row["primary"])
            out.bounds.left, out.bounds.top = row["x"], row["y"]
            out.bounds.right = row["x"] + row["width"]
            out.bounds.bottom = row["y"] + row["height"]
            return True

        def devices(parent, index, device, flags):
            self.assertEqual(flags, int(parent is not None))
            if index >= (1 if parent else 2):
                return False
            out = device._obj
            out.flags = 1
            if parent is None:
                row = rows[index]
                out.name, out.id, out.label = row["name"], row["hardware"], row["adapter"]
            else:
                out.id = next(r["path"] for r in rows if r["name"] == parent)
            return True

        user.EnumDisplayMonitors.side_effect = displays
        user.GetMonitorInfoW.side_effect = bounds
        user.EnumDisplayDevicesW.side_effect = devices
        display_identity._display_api.cache_clear()
        self.addCleanup(display_identity._display_api.cache_clear)
        with patch.object(display_identity.ct, "WinDLL", return_value=user), \
                patch.object(display_identity.ct, "WINFUNCTYPE", return_value=lambda f: f):
            self.assertEqual(display_identity.enumerate_displays(), rows)
            user.GetMonitorInfoW.side_effect = None
            user.GetMonitorInfoW.return_value = False
            self.assertIsNone(display_identity.find_virtual_display(VIRTUAL_PATH))
            user.SetThreadDpiAwarenessContext.assert_called_with(47)

    def test_overlay_moves_with_virtual_screen_and_hides_on_removal(self):
        user, gdi = Mock(), Mock()
        user.CreateWindowExW.return_value = 100
        gdi.CreateFontW.return_value = 101
        gdi.CreateRoundRectRgn.return_value = 102
        moved = dict(EXTENDED, x=3840, y=240)
        with patch.object(badge.ct, "WinDLL", side_effect=[user, gdi]), \
                patch.object(display_identity, "enumerate_displays",
                             side_effect=[[PRIMARY, EXTENDED], [PRIMARY, moved], OSError()]):
            window = badge._Badge(VIRTUAL_PATH)
            for expected in (EXTENDED, moved):
                window.show("peer-relay")
                x, y, width, height = user.SetWindowPos.call_args.args[2:6]
                self.assertGreaterEqual(x, expected["x"])
                self.assertGreaterEqual(y, expected["y"])
                self.assertLess(x + width, expected["x"] + expected["width"])
                self.assertLess(y + height, expected["y"] + expected["height"])
            window.show("peer-relay")
            self.assertIsNone(window.hwnd)
        self.assertEqual(user.DestroyWindow.call_count, 2)
        user.GetSystemMetrics.assert_not_called()
        user.SetForegroundWindow.assert_not_called()

    def test_invalid_config_does_not_create_a_primary_screen_badge(self):
        with patch.object(badge, "_tcp", return_value=(PID, {})), \
                patch.object(badge.display_target, "read", side_effect=RuntimeError()), \
                patch.object(badge, "_Processes") as processes, patch.object(badge, "_Badge") as window, \
                patch.dict(badge.os.environ, LOCALAPPDATA="mock"):
            badge.watch(321, 100)
        processes.assert_not_called()
        window.assert_not_called()

    def test_remote_session_pins_the_configured_monitor(self):
        config = {"monitor_device_path": VIRTUAL_PATH}
        with patch.object(badge, "_tcp", side_effect=[(PID, {}), (PID, sockets())]), \
                patch.object(badge.display_target, "read", return_value=config) as read, \
                patch.object(badge, "_media_open", return_value=True), \
                patch.object(badge, "_Processes") as processes, patch.object(badge, "_Log") as log, \
                patch.object(badge, "_Sampling") as sampling, patch.object(badge, "_Badge") as window, \
                patch.dict(badge.os.environ, LOCALAPPDATA="mock"):
            processes.return_value.alive.side_effect = [True, False]
            log.return_value.events.return_value = ["connected"]
            sampling.return_value.poll.return_value = "direct"
            badge.watch(321, 100)
        read.assert_called_once_with(Path("mock/GTA6Home/Sunshine/config"))
        window.assert_called_once_with(VIRTUAL_PATH)
        window.return_value.show.assert_called_once_with("direct")


class SamplingTests(unittest.TestCase):
    def setUp(self):
        self.status = self.enterContext(patch.object(remote_dialog, "_read_status"))
        self.monitor = self.enterContext(patch.object(remote_path, "PathMonitor")).return_value
        self.status.return_value = remote_dialog.Status(True, ROUTE[1], ROUTE[0])
        self.enterContext(patch.object(badge.time, "monotonic", return_value=1))
        worker = self.enterContext(patch.object(badge.threading, "Thread"))
        worker.side_effect = lambda target, **opt: SimpleNamespace(start=target)

    def test_wrong_or_disabled_windows_policy_skips_tailscale(self):
        for state in (remote_dialog.Status(False), remote_dialog.Status(True, "100.83.4.45", ROUTE[0])):
            self.status.return_value = state
            reader = badge._Sampling(ROUTE)
            self.assertIsNone(reader.poll(1))
            self.assertIsNone(reader.poll(2))
            self.monitor.sample.assert_not_called()

    def test_only_live_routes_render_and_stale_result_expires(self):
        for path in ("direct", "peer-relay", "derp", "offline", "unknown", "idle"):
            self.monitor.sample.return_value = remote_path.PathSample(path)
            reader = badge._Sampling(ROUTE)
            self.assertIsNone(reader.poll(1))
            self.assertEqual(reader.poll(2), path if path in badge.LABELS else None)
            self.assertIsNone(reader.poll(10))

    def test_lan_session_never_creates_overlay_or_queries_tailnet(self):
        self.enterContext(patch.object(badge, "_tcp", side_effect=[(PID, {}), (PID, sockets(LAN))]))
        self.enterContext(patch.object(badge, "_media_open", return_value=True))
        process = self.enterContext(patch.object(badge, "_Processes")).return_value
        process.alive.side_effect = [True, False]
        log = self.enterContext(patch.object(badge, "_Log")).return_value
        log.events.return_value = ["connected"]
        self.enterContext(patch.dict(badge.os.environ, LOCALAPPDATA="mock"))
        window = self.enterContext(patch.object(badge, "_Badge"))
        badge.watch(7892, 500)
        window.assert_not_called()
        self.status.assert_not_called()
        self.monitor.sample.assert_not_called()

    def test_badge_style_and_placement_are_nonactivating_and_click_through(self):
        user, gdi = Mock(), Mock()
        user.GetSystemMetrics.side_effect = [1920, 1080, 1920, 1080]
        user.CreateWindowExW.return_value = 100
        gdi.CreateFontW.return_value = 101
        gdi.CreateRoundRectRgn.return_value = 102
        with patch.object(badge.ct, "WinDLL", side_effect=[user, gdi]):
            window = badge._Badge()
            window.show("direct")
            window.show("direct")
            window.hide()
        user.CreateWindowExW.assert_called_once()
        style, _, text, _, x, y, width, height = user.CreateWindowExW.call_args.args[:8]
        self.assertIn("P2P", text)
        self.assertEqual(style & 0x080800A8, 0x080800A8)
        self.assertLess(x + width, 1920)
        self.assertGreater(y, 810)
        self.assertLess(y + height, 1080)
        self.assertEqual(user.SetWindowPos.call_args.args[-1] & 0x10, 0x10)
        user.SetForegroundWindow.assert_not_called()
        user.DestroyWindow.assert_called_once()
        gdi.DeleteObject.assert_called_once()


if __name__ == "__main__":
    unittest.main()
