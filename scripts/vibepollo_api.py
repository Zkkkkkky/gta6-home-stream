"""Loopback-only Vibepollo management. Session cookies live only in this process."""
import http.client
from http.cookies import CookieError, SimpleCookie
import json
from pathlib import Path
import ssl
import threading
from typing import Callable


_lock = threading.Lock()
_session = None


class _Unauthorized(RuntimeError):
    pass


class _Session:
    def __init__(self, pem):
        self.pem = pem
        self.der = ssl.PEM_cert_to_DER_cert(pem)
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.context.check_hostname = False
        self.context.load_verify_locations(cadata=pem)
        self.context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
        self.cookies = {}
        self.logged_in = False

    def request(self, method, endpoint, payload=None, *, csrf=None, password=None):
        conn = http.client.HTTPSConnection("127.0.0.1", 47990, context=self.context,
                                           timeout=4 if method == "GET" else 18)
        try:
            conn.connect()
            if conn.sock.getpeercert(binary_form=True) != self.der:
                raise RuntimeError("本机管理证书与家庭串流不匹配")
            headers = {"Content-Type": "application/json", "Accept": "application/json"}
            if self.cookies:
                headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
            if csrf is not None:
                headers["X-CSRF-Token"] = csrf
            if password is not None:
                payload = {"username": "home", "password": password().decode("utf-8"),
                           "remember_me": False}
            body = None if payload is None else json.dumps(payload).encode("utf-8")
            conn.request(method, "/api/" + endpoint, body, headers)
            response = conn.getresponse()
            if response.status == 401:
                raise _Unauthorized("本机管理接口返回 HTTP 401")
            if not 200 <= response.status < 300:
                raise RuntimeError(f"本机管理接口返回 HTTP {response.status}")
            data = response.read()
            result = json.loads(data) if data else {}
            received = False
            for key, value in response.getheaders():
                if key.lower() != "set-cookie":
                    continue
                jar = SimpleCookie()
                jar.load(value)
                for name, cookie in jar.items():
                    if cookie.value and cookie["max-age"] != "0":
                        self.cookies[name] = cookie.coded_value
                        received = True
                    else:
                        self.cookies.pop(name, None)
            if password is not None and (not received or not self.cookies or
                                         isinstance(result, dict) and result.get("status") is False):
                raise RuntimeError("本机管理登录未获得有效会话")
            return result
        except (CookieError, ValueError, http.client.HTTPException):
            # Response bodies, cookies and credentials must never enter diagnostics.
            raise RuntimeError("本机管理接口返回的数据无效") from None
        finally:
            conn.close()

    def token(self):
        data = self.request("GET", "csrf-token")
        token = data.get("csrf_token") if isinstance(data, dict) else None
        if not isinstance(token, str) or not token or not token.isascii() or not token.isprintable():
            raise RuntimeError("本机管理接口未返回有效 CSRF 令牌")
        return token

    def login(self, password):
        self.cookies.clear()
        self.request("POST", "auth/login", csrf=self.token(), password=password)
        self.logged_in = True


def api(cert: Path, password: Callable[[], bytes], endpoint: str, payload=None, *, method=None):
    """Use one pinned host session, serializing authentication, CSRF and cookie rotation."""
    global _session
    method = method or ("GET" if payload is None else "POST")
    with _lock:
        pem = cert.read_text("ascii").strip()
        if _session is None or _session.pem != pem:
            _session = _Session(pem)
        for attempt in range(2):
            if not _session.logged_in:
                _session.login(password)
            try:
                csrf = None if method == "GET" else _session.token()
                return _session.request(method, endpoint, payload, csrf=csrf)
            except _Unauthorized:
                _session.logged_in = False
                _session.cookies.clear()
                if attempt:
                    raise
