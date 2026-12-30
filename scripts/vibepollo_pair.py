"""Manual, local PIN approval for Vibepollo's single-request pairing API."""
from ipaddress import IPv4Address, IPv4Network
import re
import secrets
import threading
import time
from uuid import UUID

import pairing_watch


LAN = IPv4Network("192.168.1.0/24")
STREAM_PERMISSIONS = 0x07001F00  # list, view, launch and input only
_pairing = threading.Lock()
_REVIEW = "请检查「已配对设备」中的新增设备和权限，必要时手动取消本次配对。"


def _source(loopback):
    # TCP presence can veto an explicit approval. It cannot identify a pending
    # pairing or prove that a PIN belongs to the observed peer.
    try:
        listeners, peers = pairing_watch._tcp_snapshot()
    except (OSError, ValueError):
        raise RuntimeError("无法核对本机配对连接，请稍后重试。") from None
    if len(peers) != 1:
        raise RuntimeError("请只让一台设备发起配对，核对手机和电脑托盘通知后再确认。")
    peer = next(iter(peers))

    def allowed(ip):
        if not isinstance(ip, IPv4Address):
            return False
        if loopback:
            return ip.is_loopback
        return ip in LAN and ip not in (LAN.network_address, LAN.broadcast_address)

    if not allowed(peer) or not any(ip == IPv4Address(0) or allowed(ip) for ip in listeners):
        raise RuntimeError("只允许本机回环测试。" if loopback else "请在家庭 Wi-Fi 下配对。")
    return peer


def _clients(api):
    # Retain only identity and stable access settings, never credentials or live status.
    try:
        result = api("clients/list")
        rows = result["named_certs"]
        if not isinstance(rows, list) or result.get("status") is False:
            raise ValueError
        clients = {}
        for row in rows:
            uid, name = row["uuid"], row["name"]
            parsed = UUID(uid)
            if (not parsed.int or str(parsed) != uid.lower() or uid.lower() in clients
                    or not isinstance(name, str)):
                raise ValueError
            clients[uid.lower()] = {key: row.get(key) for key in (
                "uuid", "name", "perm", "allow_client_commands", "allow_sleep")}
        return clients
    except Exception:
        raise RuntimeError("无法核实已配对设备列表。") from None


def _new_client(before, current, name):
    if any(current.get(uid) != row for uid, row in before.items()):
        raise RuntimeError("原有设备信息发生变化，已停止设置权限。")
    added = current.keys() - before.keys()
    if not added:
        return None
    if len(added) != 1:
        raise RuntimeError("有多个新增设备，已停止设置权限。")
    client = current[added.pop()]
    if client["name"] != name:
        raise RuntimeError("无法唯一确认本次新增设备，已停止设置权限。")
    return client


def _limit(api, before, name):
    # A successful PIN submission precedes the client's final handshake.
    for attempt in range(41):
        if attempt:
            time.sleep(0.2)
        client = _new_client(before, _clients(api), name)
        if client is not None:
            break
    else:
        raise RuntimeError("未确认到新的配对记录，请检查手机连接。")
    update = {"uuid": client["uuid"], "name": name, "perm": STREAM_PERMISSIONS,
              "allow_client_commands": False, "allow_sleep": False}
    try:
        accepted = api("clients/update", update).get("status") is True
    except Exception:
        accepted = False
    if not accepted:
        raise RuntimeError("未能限制新设备的串流权限。")
    saved = _new_client(before, _clients(api), name)
    if (saved != update or type(saved["perm"]) is not int or
            saved["allow_client_commands"] is not False or saved["allow_sleep"] is not False):
        raise RuntimeError("新设备的串流权限未通过复核。")


def pair(api, pin, *, loopback=False):
    """Call only on explicit PIN submission, never from the panel polling loop."""
    if not isinstance(pin, str) or not re.fullmatch("[0-9]{4}", pin):
        raise ValueError("请输入手机显示的四位配对码。")
    if not _pairing.acquire(blocking=False):
        raise RuntimeError("已有配对正在进行，请等待完成。")
    try:
        peer = _source(loopback)
        before = _clients(api)
        name = ("GTA6 Local " if loopback else "GTA6 Phone ") + secrets.token_hex(6)
        if any(row["name"] == name for row in before.values()):
            raise RuntimeError("设备名称冲突，请重试。")
        if _source(loopback) != peer:
            raise RuntimeError("配对连接已变更，请重新核对手机和电脑托盘通知。")
        try:
            accepted = api("pin", {"pin": pin, "name": name}).get("status") is True
        except Exception:
            raise RuntimeError("未能确认配对结果。" + _REVIEW) from None
        if not accepted:
            raise RuntimeError("配对未获确认，请核对托盘通知和手机上的配对码。")
        try:
            _limit(api, before, name)
        except RuntimeError as exc:
            raise RuntimeError(str(exc) + _REVIEW) from None
    finally:
        _pairing.release()
