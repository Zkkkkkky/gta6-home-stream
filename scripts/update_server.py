"""Serve only the signed Android release on the current home LAN interface."""
import argparse
import base64
import errno
import hashlib
from http.server import BaseHTTPRequestHandler
from ipaddress import IPv4Address, IPv4Network
import json
import os
import re
import socket
from socketserver import TCPServer, ThreadingMixIn
import threading

if __package__:
    from . import host
else:
    import host


PORT = 48152
LAN = IPv4Network("192.168.1.0/24")
MOBILE = host.ROOT / "mobile"
MANIFEST = "/update.json"
APK = "/GTA6-Home.apk"
TYPES = {MANIFEST: "application/json", APK: "application/vnd.android.package-archive"}
MAX_APK = 128 * 1024 * 1024
MAX_CLIENTS = 3
WRITE_SIZE = 128 * 1024


def _local(ip):
    try:
        address = IPv4Address(ip)
        return str(address) == ip and address in LAN and address not in (LAN.network_address, LAN.broadcast_address)
    except ValueError:
        return False


def _online(ip):
    try:
        return _local(ip) and host.home_ip() == ip and host.running()
    except OSError:
        return False


def _read(name, limit):
    path = MOBILE / name
    if MOBILE.is_symlink() or getattr(MOBILE, "is_junction", lambda: False)() or path.is_symlink() or not path.is_file():
        raise ValueError("Invalid update file")
    with path.open("rb") as source:
        if os.fstat(source.fileno()).st_size > limit:
            raise ValueError("Oversized update file")
        return source.read(limit + 1)


def _release(target):
    # Read fresh bytes for each request. Never reopen the APK after verifying it:
    # a publisher can replace either file independently during a download.
    raw = _read("update.json", 8191)
    meta = json.loads(raw.decode("utf-8"))
    if (not isinstance(meta, dict)
            or set(meta) != {"package", "versionCode", "versionName", "size", "sha256", "signature"}
            or meta["package"] != "cn.home.streamgateway"
            or type(meta["versionCode"]) is not int or meta["versionCode"] < 1
            or not isinstance(meta["versionName"], str) or not meta["versionName"].strip()
            or type(meta["size"]) is not int or not 0 < meta["size"] <= MAX_APK
            or not isinstance(meta["sha256"], str) or not re.fullmatch("[0-9a-f]{64}", meta["sha256"])
            or not isinstance(meta["signature"], str) or not meta["signature"]):
        raise ValueError("Invalid manifest")
    # Only validate encoding here. Signature verification belongs to the Android client.
    signature = base64.b64decode(meta["signature"], validate=True)
    if base64.b64encode(signature).decode("ascii") != meta["signature"]:
        raise ValueError("Invalid signature encoding")
    apk = _read("GTA6-Home.apk", meta["size"])
    if len(apk) != meta["size"] or hashlib.sha256(apk).hexdigest() != meta["sha256"]:
        raise ValueError("Release files do not match")
    return raw if target == MANIFEST else apk


class UpdateHandler(BaseHTTPRequestHandler):
    timeout = 8

    def log_message(self, *args):
        pass

    def send_error(self, code, message=None, explain=None):
        self._headers(code, 0)

    def _headers(self, code, size):
        self.close_connection = True
        self.send_response_only(code)
        self.send_header("Connection", "close")
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if code == 200:
            self.send_header("Content-Type", TYPES[self.path])
        if code == 405:
            self.send_header("Allow", "GET, HEAD")
        self.end_headers()

    def parse_request(self):
        if not super().parse_request():
            return False
        if self.request_version not in ("HTTP/1.0", "HTTP/1.1"):
            self.send_error(400)
            return False
        if self.command not in ("GET", "HEAD"):
            self.send_error(405)
            return False
        # BaseHTTPRequestHandler normalizes leading double slashes. Require the
        # unmodified request target to match an exact endpoint, including case.
        if self.path not in TYPES or self.requestline.split()[1] != self.path:
            self.send_error(404)
            return False
        return True

    def do_GET(self):
        try:
            data = _release(self.path)
        except (ValueError, OSError, RecursionError):
            self.send_error(503)
            return
        if not _online(self.server.server_address[0]):
            self.send_error(503)
            return
        self._headers(200, len(data))
        if self.command == "GET":
            # sendall's timeout covers a complete write. Apply it to blocks so
            # slow Wi-Fi can keep making progress until the overall deadline.
            body = memoryview(data)
            for start in range(0, len(body), WRITE_SIZE):
                self.wfile.write(body[start:start + WRITE_SIZE])

    do_HEAD = do_GET


class UpdateServer(ThreadingMixIn, TCPServer):
    daemon_threads = True
    block_on_close = False
    timeout = 2

    def __init__(self, ip):
        if not _local(ip):
            raise ValueError("Expected a home IPv4 address")
        self.slots = threading.BoundedSemaphore(MAX_CLIENTS)
        super().__init__((ip, PORT), UpdateHandler)

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def verify_request(self, request, client_address):
        return _local(client_address[0])

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        # In addition to the idle timeout, bound an entire slow transfer.
        def expire():
            try:
                request.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        deadline = threading.Timer(60, expire)
        try:
            deadline.start()
            super().process_request_thread(request, client_address)
        finally:
            deadline.cancel()
            self.slots.release()

    def handle_error(self, request, client_address):
        pass


def serve(ip):
    if not _online(ip):
        return
    try:
        with UpdateServer(ip) as server:
            while _online(ip):
                server.handle_request()
    except OSError as exc:
        # Windows can return WSAEACCES when another instance holds an exclusive socket.
        if exc.errno not in (errno.EADDRINUSE, errno.EADDRNOTAVAIL) and getattr(exc, "winerror", 0) not in (10013, 10048, 10049):
            raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True)
    serve(parser.parse_args().host)
