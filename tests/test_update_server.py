"""No listener or Sunshine connection. All HTTP traffic stays in memory."""
import base64
import errno
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import update_server as updates


IP = "192.168.1.52"
PHONE = ("192.168.1.90", 55555)


class MemoryClient:
    def __init__(self, request, after_headers=None):
        self.input = BytesIO(request)
        self.output = bytearray()
        self.after_headers = after_headers

    def makefile(self, mode, bufsize):
        return self.input

    def settimeout(self, timeout):
        self.timeout = timeout

    def sendall(self, data):
        self.output.extend(data)
        if self.after_headers:
            self.after_headers()
            self.after_headers = None


class UpdateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.apk = self.root / "GTA6-Home.apk"
        self.manifest = self.root / "update.json"
        self.enterContext(patch.object(updates, "MOBILE", self.root))
        self.running = self.enterContext(patch.object(updates.host, "running", return_value=True))
        self.home = self.enterContext(patch.object(updates.host, "home_ip", return_value=IP))
        self.publish()

    def publish(self, data=b"APK\x00fixture", **overrides):
        self.apk.write_bytes(data)
        meta = {
            "package": "cn.home.streamgateway", "versionCode": 5, "versionName": "2.2",
            "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "signature": base64.b64encode(b"test signature").decode("ascii"),
        }
        meta.update(overrides)
        self.manifest.write_text(json.dumps(meta), encoding="utf-8")

    def request(self, endpoint="/update.json", method="GET", after_headers=None):
        request = f"{method} {endpoint} HTTP/1.1\r\nHost: {IP}:48152\r\n\r\n".encode()
        client = MemoryClient(request, after_headers)
        server = SimpleNamespace(server_address=(IP, 48152))
        updates.UpdateHandler(client, PHONE, server)
        self.assertEqual(client.timeout, 8)
        headers, body = bytes(client.output).split(b"\r\n\r\n", 1)
        lines = headers.decode().split("\r\n")
        code = int(lines[0].split()[1])
        fields = dict(line.split(": ", 1) for line in lines[1:])
        self.assertNotIn("Location", fields)
        self.assertNotIn("Server", fields)
        self.assertEqual(fields["Connection"], "close")
        return code, fields, body

    def test_get_and_head(self):
        for path, file, mime in [("/update.json", self.manifest, "application/json"),
                                 ("/GTA6-Home.apk", self.apk, "application/vnd.android.package-archive")]:
            for method in ("GET", "HEAD"):
                code, fields, body = self.request(path, method)
                self.assertEqual(code, 200)
                self.assertEqual(body, file.read_bytes() if method == "GET" else b"")
                self.assertEqual(int(fields["Content-Length"]), file.stat().st_size)
                self.assertEqual(fields["Content-Type"], mime)
                self.assertEqual(fields["Cache-Control"], "no-store")

    def test_exact_paths_and_methods_only(self):
        for path in ("/", "//update.json", "/update.json/", "/update.json?test=1", "/GTA6-Home.apk#x",
                     "/gta6-home.apk", "/..%2fupdate.json", "/sub/../update.json", r"/..\update.json",
                     "http://192.168.1.52/update.json", "/launcher.json", "/%75pdate.json"):
            with self.subTest(path=path):
                code, _, body = self.request(path)
                self.assertEqual((code, body), (404, b""))
        for method in ("PUT", "POST", "OPTIONS", "DELETE", "TRACE", "PATCH"):
            self.assertEqual(self.request(method=method)[0], 405)

    def test_large_body_is_written_in_bounded_blocks(self):
        payload = b"X" * (updates.WRITE_SIZE * 2 + 17)
        self.publish(payload)
        sizes = []
        original = MemoryClient.sendall
        def record(client, data):
            sizes.append(len(data))
            original(client, data)
        with patch.object(MemoryClient, "sendall", record):
            code, headers, body = self.request("/GTA6-Home.apk")
        self.assertEqual(code, 200)
        self.assertEqual(int(headers["Content-Length"]), len(payload))
        self.assertEqual(body, payload)
        self.assertEqual(sizes[1:], [updates.WRITE_SIZE, updates.WRITE_SIZE, 17])

    def test_incomplete_release_is_not_published(self):
        for overrides in ({"size": 0}, {"size": True}, {"size": updates.MAX_APK + 1},
                          {"versionCode": False}, {"versionName": " "}, {"extra": 1},
                          {"package": "other"}, {"signature": ""}, {"signature": "not base64"},
                          {"sha256": "a" * 64}, {"sha256": "F" * 64}):
            with self.subTest(overrides=overrides):
                self.publish(**overrides)
                self.assertEqual(self.request()[0], 503)
                self.assertEqual(self.request("/GTA6-Home.apk", "HEAD")[0], 503)
        self.publish()
        self.apk.write_bytes(b"X" * self.apk.stat().st_size)
        self.assertEqual(self.request("/GTA6-Home.apk")[0], 503)
        self.apk.unlink()
        self.assertEqual(self.request()[0], 503)
        self.manifest.write_text("{", encoding="utf-8")
        self.assertEqual(self.request()[0], 503)
        self.manifest.unlink()
        self.assertEqual(self.request()[0], 503)

    def test_live_update_and_verified_snapshot(self):
        old = self.apk.read_bytes()
        new = b"new release"
        code, _, data = self.request("/GTA6-Home.apk", after_headers=lambda: self.publish(new, versionCode=6))
        self.assertEqual((code, data), (200, old))
        self.assertEqual(self.request("/GTA6-Home.apk")[2], new)
        self.assertEqual(json.loads(self.request()[2])["versionCode"], 6)

    def test_allowed_sources_and_fixed_bind(self):
        with patch.object(updates.TCPServer, "__init__", return_value=None) as bind:
            for address in ("0.0.0.0", "127.0.0.1", "::1", "::ffff:192.168.1.2", "localhost",
                            "192.168.1.0", "192.168.1.255", "192.168.0.2", "10.1.1.20"):
                with self.assertRaises(ValueError):
                    updates.UpdateServer(address)
                self.assertFalse(updates.UpdateServer.verify_request(None, None, (address, 1)))
            bind.assert_not_called()
            server = updates.UpdateServer(IP)
            bind.assert_called_once_with((IP, 48152), updates.UpdateHandler)
            self.assertTrue(server.verify_request(None, PHONE))

    def test_lifecycle_and_port_conflict(self):
        with patch.object(updates, "UpdateServer") as constructor:
            self.running.return_value = False
            updates.serve(IP)
            constructor.assert_not_called()
            self.assertEqual(self.request()[0], 503)
            self.running.return_value = True
            self.home.return_value = "192.168.1.99"
            updates.serve(IP)
            constructor.assert_not_called()
            self.assertEqual(self.request("/GTA6-Home.apk")[0], 503)
            self.home.return_value = IP
            server = constructor.return_value.__enter__.return_value
            self.running.side_effect = [True, True, False]
            updates.serve(IP)
            server.handle_request.assert_called_once()
            constructor.return_value.__exit__.assert_called_once()
            self.running.side_effect = None
            constructor.side_effect = OSError(errno.EADDRINUSE, "already running")
            updates.serve(IP)

    def test_concurrency_limit(self):
        with patch.object(updates.TCPServer, "__init__", return_value=None):
            server = updates.UpdateServer(IP)
        with patch.object(updates.ThreadingMixIn, "process_request") as schedule:
            for _ in range(updates.MAX_CLIENTS):
                server.process_request(Mock(), PHONE)
            rejected = Mock()
            server.process_request(rejected, PHONE)
            rejected.close.assert_called_once()
            self.assertEqual(schedule.call_count, updates.MAX_CLIENTS)
            with patch.object(updates.ThreadingMixIn, "process_request_thread"), patch.object(updates.threading, "Timer") as timer:
                server.process_request_thread(Mock(), PHONE)
                timer.return_value.cancel.assert_called_once()
            server.process_request(Mock(), PHONE)
            self.assertEqual(schedule.call_count, updates.MAX_CLIENTS + 1)


if __name__ == "__main__":
    unittest.main()
