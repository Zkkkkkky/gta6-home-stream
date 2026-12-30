"""Offline management transport tests. No network, credentials or TLS files are used."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import vibepollo_api as client


class VibepolloApiTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(client, "_session", None))
        self.context = self.enterContext(patch.object(client.ssl, "SSLContext"))
        self.context.return_value.verify_flags = 0
        self.enterContext(patch.object(client.ssl, "PEM_cert_to_DER_cert",
                                       side_effect=lambda pem: pem.encode()))
        self.transport = self.enterContext(patch.object(client.http.client, "HTTPSConnection"))
        self.cert = Mock(spec=Path)
        self.cert.read_text.return_value = "server"
        self.password = Mock(return_value=b"mock-pass")
        self.connections = []
        self.calls = []
        self.pending = []
        self.transport.side_effect = self.connect

    def connect(self, address, port, *, context, timeout):
        self.assertEqual((address, port), ("127.0.0.1", 47990))
        self.assertIs(context, self.context.return_value)
        self.assertIn(timeout, (4, 18))
        conn = self.pending.pop(0)
        self.connections.append(conn)

        def request(method, path, data, headers):
            conn.connect.assert_called_once_with()
            conn.sock.getpeercert.assert_called_once_with(binary_form=True)
            self.assertNotIn("Authorization", headers)
            self.calls.append((method, path, json.loads(data) if data else None, headers))

        conn.request.side_effect = request
        return conn

    def reply(self, data=None, *, status=200, cookies=(), peer=b"server"):
        conn = Mock()
        conn.sock.getpeercert.return_value = peer
        response = conn.getresponse.return_value
        response.status = status
        response.getheaders.return_value = [("Set-Cookie", value) for value in cookies]
        response.read.return_value = data if isinstance(data, bytes) else json.dumps(data or {}).encode()
        self.pending.append(conn)
        return conn

    def login(self, session="first", peer=b"server"):
        self.reply({"csrf_token": "before"}, cookies=["pre=initial; Path=/"], peer=peer)
        self.reply({"status": True}, cookies=["pre=; Max-Age=0", f"sid={session}; Secure; HttpOnly; Path=/"],
                   peer=peer)

    def api(self, *args, **kwargs):
        return client.api(self.cert, self.password, *args, **kwargs)

    def tearDown(self):
        for conn in self.connections:
            conn.close.assert_called_once_with()
        self.assertFalse(self.pending, "An expected request was never made")

    def test_pinned_login_rotation_and_authenticated_delete(self):
        self.login()
        self.reply({"apps": []}, cookies=["sid=second; HttpOnly; Secure"])
        self.reply({"csrf_token": "after"})
        self.reply({"status": True})
        self.assertEqual(self.api("apps"), {"apps": []})
        self.assertEqual(self.api("pin", {"pairing_id": "fixture"}, method="DELETE"), {"status": True})
        self.assertEqual([c[:2] for c in self.calls], [
            ("GET", "/api/csrf-token"), ("POST", "/api/auth/login"), ("GET", "/api/apps"),
            ("GET", "/api/csrf-token"), ("DELETE", "/api/pin")])
        self.assertEqual(self.calls[1][2], {"username": "home", "password": "mock-pass", "remember_me": False})
        self.assertEqual(self.calls[1][3]["X-CSRF-Token"], "before")
        self.assertEqual(self.calls[1][3]["Cookie"], "pre=initial")
        self.assertEqual(self.calls[2][3]["Cookie"], "sid=first")
        self.assertEqual(self.calls[3][3]["Cookie"], "sid=second")
        self.assertEqual(self.calls[4][3]["Cookie"], "sid=second")
        self.assertEqual(self.calls[4][3]["X-CSRF-Token"], "after")
        self.assertEqual(self.calls[4][2], {"pairing_id": "fixture"})
        self.password.assert_called_once_with()
        self.context.assert_called_once_with(client.ssl.PROTOCOL_TLS_CLIENT)
        self.context.return_value.load_verify_locations.assert_called_once_with(cadata="server")
        self.assertTrue(self.context.return_value.verify_flags & client.ssl.VERIFY_X509_PARTIAL_CHAIN)

    def test_401_refreshes_session_and_token_before_retrying_write(self):
        self.login()
        self.reply({"csrf_token": "expired"})
        self.reply(status=401)
        self.login("fresh")
        self.reply({"csrf_token": "new"})
        self.reply({"ok": True})
        self.assertEqual(self.api("apps/close", {}), {"ok": True})
        self.assertNotIn("Cookie", self.calls[4][3])
        self.assertEqual(self.calls[-1][:3], ("POST", "/api/apps/close", {}))
        self.assertEqual(self.calls[-1][3]["Cookie"], "sid=fresh")
        self.assertEqual(self.calls[-1][3]["X-CSRF-Token"], "new")
        self.assertEqual(self.password.call_count, 2)

    def test_401_during_csrf_and_repeat_401_are_bounded(self):
        self.login()
        self.reply(status=401)
        self.login("second")
        self.reply(status=401)
        with self.assertRaisesRegex(RuntimeError, "401"):
            self.api("pin", {})
        self.assertEqual(self.password.call_count, 2)
        self.assertFalse(any(path == "/api/pin" for _, path, _, _ in self.calls))

    def test_wrong_peer_never_receives_login_cookie_or_write(self):
        self.reply({"csrf_token": "before"})
        login = self.reply(peer=b"wrong")
        with self.assertRaisesRegex(RuntimeError, "证书"):
            self.api("apps")
        self.password.assert_not_called()
        login.request.assert_not_called()
        self.login()
        self.reply({"csrf_token": "after"})
        write = self.reply(peer=b"wrong")
        with self.assertRaisesRegex(RuntimeError, "证书"):
            self.api("pin", {"pin": "1234"})
        write.request.assert_not_called()

    def test_changed_certificate_requires_fresh_session(self):
        self.login()
        self.reply({})
        self.api("apps")
        self.cert.read_text.return_value = "replacement"
        self.login("replacement", peer=b"replacement")
        self.reply({}, peer=b"replacement")
        self.api("apps")
        self.assertNotIn("Cookie", self.calls[3][3])
        self.assertEqual(self.calls[-1][3]["Cookie"], "sid=replacement")
        self.assertEqual(self.password.call_count, 2)

    def test_missing_or_malformed_credentials_do_not_leak_or_send_requests(self):
        self.reply({"csrf_token": "hidden\r\nInvalid: secret"})
        with self.assertRaisesRegex(RuntimeError, "CSRF"):
            self.api("apps")
        self.password.assert_not_called()
        self.reply({"csrf_token": "valid"})
        self.reply({"status": True})
        with self.assertRaisesRegex(RuntimeError, "会话"):
            self.api("apps")
        self.reply({"csrf_token": "valid"})
        self.reply(b"secret invalid response", status=401)
        with self.assertRaisesRegex(RuntimeError, "401"):
            self.api("apps")
        self.login()
        self.reply(b"secret invalid response")
        with self.assertRaises(RuntimeError) as caught:
            self.api("apps")
        self.assertNotIn("secret", str(caught.exception))
        self.assertNotIn("mock-pass", str(caught.exception))

    def test_never_follow_redirect_or_replay_non_401_failure(self):
        self.login()
        self.reply({"csrf_token": "valid"})
        self.reply(status=302)
        with self.assertRaisesRegex(RuntimeError, "302"):
            self.api("pin", {})
        self.reply(status=403)
        with self.assertRaisesRegex(RuntimeError, "403"):
            self.api("clients/list")
        self.password.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
