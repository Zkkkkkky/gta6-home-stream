"""Local-only management of a dedicated portable Sunshine instance."""
import base64
import ctypes as ct
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import subprocess
import sys
import time
import uuid
import display_target

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "runtime"
BIN = Path(os.environ["LOCALAPPDATA"]) / "GTA6Home" / "Sunshine"
CONFIG = BIN / "config"
CERT = CONFIG / "credentials" / "cacert.pem"
LOGIN = CONFIG / "admin.dpapi"
LAN = ipaddress.ip_network("192.168.1.0/24")
APP = "GTA6"
POWERSHELL = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"


def vibepollo():
    # Only the verified, migrated copy carries this marker. Existing Sunshine
    # installations must keep their configuration and authentication flow.
    marker = CONFIG / "home-vibepollo"
    return marker.is_file() and marker.read_text("ascii").strip() == "2.18.9"


def game_display():
    target = display_target.read(CONFIG)
    if target and not vibepollo():
        raise RuntimeError("独立屏需要已配置的 Vibepollo 主机")
    return target


def app_settings():
    def command(script):
        return subprocess.list2cmdline([str(POWERSHELL), "-NoProfile", "-NonInteractive",
                  "-ExecutionPolicy", "RemoteSigned", "-WindowStyle", "Hidden", "-File",
                  str(ROOT / "scripts" / script)])
    settings = {"name": APP, "working-dir": str(BIN), "image-path": "box.png",
            "detached": [command("Start-Vodka.ps1")], "cmd": command("Watch-Game.ps1"),
            "wait-all": False, "auto-detach": False}
    if vibepollo():
        settings.update({"uuid": str(uuid.uuid5(uuid.NAMESPACE_URL, "cn.home.streamgateway/GTA6")),
                         "allow-client-commands": False, "virtual-display": False, "elevated": False})
    target = game_display()
    if target:
        settings.update({"display-output": target["device_id"], "virtual-screen": False,
                         "prep-cmd": [{"do": command("Check-GameDisplay.ps1"), "undo": "", "elevated": False}]})
    return settings


def app_catalog():
    data = {"env": {}, "apps": [app_settings()]}
    if vibepollo():
        # Without these two opt-outs the host adds new system apps at startup.
        data["version"] = 2
        data["removed-system-apps"] = {
            key: {"name": "Remote " + key.title(), "image-path": f"remote-session/remote-{key}.png",
                  "uuid": "9a1c5a25-58fe-40e0-b9aa-7d3f0000000" + suffix}
            for key, suffix in (("input", "6"), ("monitor", "5"))
        }
    return data


def write_config():
    CONFIG.mkdir(parents=True, exist_ok=True)
    (CONFIG / "apps.json").write_text(json.dumps(app_catalog(), ensure_ascii=False, indent=2), "utf-8")
    profile = "vibepollo.conf" if vibepollo() else "sunshine.conf"
    contents = (ROOT / "scripts" / profile).read_bytes()
    target = game_display()
    if target:
        contents = contents.rstrip() + ("\noutput_name = " + target["device_id"] + "\n").encode("ascii")
    (CONFIG / "sunshine.conf").write_bytes(contents)


def prepare_display():
    """Find the exact extended display without changing the active host."""
    import display_identity
    if not vibepollo() or not running():
        raise RuntimeError("请先启动 Vibepollo 串流主机")
    target = display_target.bind_candidate(api("display-devices"), display_identity.enumerate_displays())
    display_target.check_overrides(api("clients/list")["named_certs"], target)
    return display_target.parse(json.dumps(target))


def bind_display(binding):
    """Opt in while stopped. Retain the live binding if a different panel is detected."""
    from display_identity import find_virtual_display
    if not vibepollo() or running():
        raise RuntimeError("绑定时需要先退出 Vibepollo 主机")
    target = display_target.parse(binding)
    if not find_virtual_display(target["monitor_device_path"]):
        raise RuntimeError("专用虚拟屏不可用")
    existing = game_display()
    if existing is not None and existing != target:
        raise RuntimeError("检测到其他屏幕绑定，请先核对原配置")
    if existing is None:
        with (CONFIG / "home-display.json").open("x", encoding="ascii") as out:
            json.dump(target, out, ensure_ascii=True)
    write_config()


def dpapi(value, protect):
    # Protect the local UI password with the current Windows user, never pass it on the CLI.
    class Blob(ct.Structure):
        _fields_ = [("size", ct.c_uint32), ("data", ct.c_void_p)]
    buffer = ct.create_string_buffer(value)
    source = Blob(len(value), ct.addressof(buffer))
    target = Blob()
    action = ct.windll.crypt32.CryptProtectData if protect else ct.windll.crypt32.CryptUnprotectData
    if not action(ct.byref(source), None, None, None, None, 1, ct.byref(target)):
        raise ct.WinError()
    try:
        return ct.string_at(target.data, target.size)
    finally:
        ct.windll.kernel32.LocalFree(ct.c_void_p(target.data))


def api(endpoint, payload=None, *, setup=False, method=None):
    if vibepollo():
        if setup or not LOGIN.is_file():
            raise RuntimeError("缺少已迁移的本机管理账号，请恢复原主机")
        import vibepollo_api
        return vibepollo_api.api(CERT, lambda: dpapi(LOGIN.read_bytes(), False),
                                 endpoint, payload, method=method)
    # Trust only this portable instance's certificate, even if another process owns the port.
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    # Read once using Python's Unicode file API and use the same certificate for
    # the HTTPS trust store and the exact-match check. No external CA fallback.
    pem = CERT.read_text("ascii").strip()
    ctx.load_verify_locations(cadata=pem)
    ctx.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    conn = http.client.HTTPSConnection("127.0.0.1", 47990, context=ctx, timeout=4 if payload is None else 18)
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if not setup:
        initializing = CONFIG / "admin.pending"
        stored = initializing if not LOGIN.exists() and initializing.is_file() else LOGIN
        raw = b"home:" + dpapi(stored.read_bytes(), False)
        headers["Authorization"] = "Basic " + base64.b64encode(raw).decode("ascii")
    if payload is not None and not setup:
        headers["X-CSRF-Token"] = api("csrf-token")["csrf_token"]
    try:
        conn.connect()
        if conn.sock.getpeercert(binary_form=True) != ssl.PEM_cert_to_DER_cert(pem):
            raise RuntimeError("本机管理证书与家庭串流不匹配")
        body = None if payload is None else json.dumps(payload).encode()
        conn.request(method or ("GET" if body is None else "POST"), "/api/" + endpoint, body, headers)
        reply = conn.getresponse()
        data = reply.read()
        if reply.status != 200:
            raise RuntimeError(f"本机管理接口 {endpoint} 返回 HTTP {reply.status}")
        return json.loads(data)
    finally:
        conn.close()


def running():
    with socket.socket() as s:
        s.settimeout(.4)
        return s.connect_ex(("127.0.0.1", 47990)) == 0


def saved_device_count():
    """Offline hint only. Never use a disk snapshot to authorize or revoke a client."""
    try:
        state = json.loads((CONFIG / "sunshine_state.json").read_text("utf-8-sig"))
        devices = state["root"]["named_devices"]
        if isinstance(devices, list) and all(isinstance(d, dict) and d.get("uuid") for d in devices):
            return len(devices)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def start_updates():
    # The update helper serves only the release pair. It is independent of any
    # game session and exits by itself when Sunshine or this LAN disappears.
    ip = home_ip()
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    script = ROOT / "scripts/update_server.py"
    if not ip or not running() or not script.is_file() or not pythonw.is_file():
        return False
    try:
        check = subprocess.run([str(POWERSHELL), "-NoProfile", "-NonInteractive",
                                "-ExecutionPolicy", "RemoteSigned", "-File",
                                str(ROOT / "scripts/UpdateFirewall.ps1"), "-Check",
                                "-Pythonw", str(pythonw), "-ExpectedAddress", ip],
                               creationflags=subprocess.CREATE_NO_WINDOW,
                               capture_output=True, timeout=18)
        if check.returncode:
            return False
        with socket.socket() as sock:
            sock.settimeout(.5)
            if sock.connect_ex((ip, 48152)) == 0:
                return True
        proc = subprocess.Popen([str(pythonw), "-B", str(script), "--host", ip], cwd=ROOT,
                                creationflags=subprocess.CREATE_NO_WINDOW,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(25):
            if proc.poll() is not None:
                return False
            with socket.socket() as sock:
                sock.settimeout(.2)
                if sock.connect_ex((ip, 48152)) == 0:
                    return True
            time.sleep(.1)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return False


def start():
    if (BIN.parent / "home-switching").exists():
        raise RuntimeError("正在切换串流主机，稍后请重新连接")
    if vibepollo() and (not LOGIN.is_file() or not CERT.is_file() or saved_device_count() is None):
        raise RuntimeError("串流主机迁移文件不完整，请恢复原主机")
    if not home_ip():
        raise RuntimeError("未找到 192.168.1.x 家庭网卡")
    check = subprocess.run([str(POWERSHELL), "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
                        "RemoteSigned", "-File", str(ROOT / "scripts/Check-Lan.ps1")],
                        creationflags=subprocess.CREATE_NO_WINDOW, capture_output=True, timeout=25)
    if check.returncode:
        raise RuntimeError("请检查有线家庭网及专用防火墙规则")
    if not running():
        target = game_display()
        if target:
            from display_identity import find_virtual_display
            if not find_virtual_display(target["monitor_device_path"]):
                raise RuntimeError("专用虚拟屏不可用，已停止启动。请检查 Windows 扩展显示设置")
        # Check before creating any config files. Never initialize an empty
        # directory if the installation is not visible to this Windows session.
        exe = BIN / "sunshine.exe"
        if not exe.is_file():
            raise FileNotFoundError(2, "找不到串流服务程序", str(exe))
        write_config()
        with (CONFIG / "boot.log").open("wb") as log:
            try:
                proc = subprocess.Popen([str(exe), "config/sunshine.conf"], executable=str(exe), cwd=BIN,
                                        creationflags=subprocess.CREATE_NO_WINDOW, stdout=log,
                                        stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
            except FileNotFoundError as exc:
                # CreateProcess usually leaves filename unset even with an explicit path.
                exc.filename = str(exe)
                raise
        for _ in range(360):
            if proc.poll() is not None:
                raise RuntimeError("启动失败，请查看 Sunshine 日志")
            if CERT.exists() and running():
                break
            time.sleep(.25)
        else:
            raise RuntimeError("启动超时，请查看 Sunshine 日志")
    initializing = CONFIG / "admin.pending"
    if not LOGIN.exists() and not initializing.exists():
        state = CONFIG / "sunshine_state.json"
        if state.is_file() and json.loads(state.read_text("utf-8-sig")).get("username"):
            raise FileNotFoundError(2, "找不到本机管理凭据", str(LOGIN))
        with initializing.open("xb") as pending_login:
            pending_login.write(dpapi(secrets.token_urlsafe(32).encode(), True))
    if not LOGIN.exists():
        password = dpapi(initializing.read_bytes(), False).decode()
        try:
            result = api("password", {"newUsername": "home", "newPassword": password,
                        "confirmNewPassword": password}, setup=True)
            if not result.get("status"):
                raise RuntimeError("未能初始化本机管理账号")
        except (RuntimeError, OSError):
            # A prior setup may have finished just before the panel was closed.
            api("apps")
        initializing.replace(LOGIN)
    apps = api("apps")["apps"]
    if len(apps) != 1 or any(apps[0].get(k) != v for k, v in app_settings().items()):
        raise RuntimeError("请退出托盘里的 Sunshine 再重新打开面板")
    target = game_display()
    if target:
        display_target.check_host(api, target)
    # Pairing should remain available even if the optional update rule is missing.
    import threading
    threading.Thread(target=start_updates, name="HomeUpdates", daemon=False).start()


def home_ip():
    addresses = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    return next((info[4][0] for info in addresses if ipaddress.ip_address(info[4][0]) in LAN), None)


def pending(loopback=False):
    if vibepollo():
        # There is no list or cancel operation in this host's PIN API.
        return []
    candidates = []
    for item in api("pin").get("pairings", []):
        addr = ipaddress.ip_address(item["address"])
        allowed = addr.is_loopback if loopback else addr in LAN
        if allowed:
            candidates.append(item)
    return candidates


def release_disconnected(watch, requests):
    """Only cancel abandoned PIN exchanges, never revoke a paired device."""
    expired = watch.stale(requests)
    if not expired:
        return requests
    current = pending()
    for item in expired:
        if not item.get("id") or item not in current:
            continue
        if sum(r["address"] == item["address"] for r in current) != 1:
            continue
        api("pin", {"pairing_id": item["id"]}, method="DELETE")
        current = pending()
    return current


def pair(pin, request_id, name, *, loopback=False):
    if not re.fullmatch("[0-9]{4}", pin):
        raise ValueError("请输入手机显示的四位配对码")
    if request_id not in [item["id"] for item in pending(loopback)]:
        raise RuntimeError("配对请求已过期，请在手机上重新点「连接电脑」获取四位码")
    result = api("pin", {"pairing_id": request_id, "pin": pin, "name": name})
    if not result.get("status"):
        raise RuntimeError("配对失败，请重新核对手机上的配对码")


def pair_local(pin, name):
    if vibepollo():
        from vibepollo_pair import pair as pair_manual
        return pair_manual(api, pin, loopback=True)
    for _ in range(50):
        requests = pending(True)
        if len(requests) == 1:
            return pair(pin, requests[0]["id"], name, loopback=True)
        if len(requests) > 1:
            raise RuntimeError("Multiple local pairing requests")
        time.sleep(.3)
    raise RuntimeError("No pending loopback pairing")


if __name__ == "__main__":
    command = sys.argv[1]
    if command == "start":
        start()
        print(f"{APP} ready on {home_ip()}")
    elif command == "display-candidate":
        print(json.dumps(prepare_display(), ensure_ascii=True))
    elif command == "bind-display":
        bind_display(sys.stdin.readline())
    elif command == "pair-local":
        pair_local(sys.stdin.readline().strip(), sys.argv[2])
        print("Paired")
    elif command == "status":
        print("Host", home_ip(), "running", running())
        if running():
            print("Apps", [a["name"] for a in api("apps")["apps"]])
            print("Paired", [c["name"] for c in api("clients/list")["named_certs"]])
