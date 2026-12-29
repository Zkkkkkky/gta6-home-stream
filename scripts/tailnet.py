"""Read trusted Android peer identities from the local Windows Tailscale client."""
from collections import Counter
import ctypes
from dataclasses import dataclass
from datetime import datetime, timezone
from ipaddress import IPv4Network, ip_address
import json
from pathlib import Path
import re
import subprocess


@dataclass(frozen=True, slots=True)
class Phone:
    address: str
    node_id: str
    name: str
    online: bool


@dataclass(frozen=True, slots=True)
class Snapshot:
    address: str
    node_id: str
    phones: tuple[Phone, ...]


# https://tailscale.com/docs/reference/reserved-ip-addresses
_POOL = IPv4Network("100.64.0.0/10")
_RESERVED = tuple(map(IPv4Network, ("100.100.0.0/24", "100.100.100.0/24",
                                    "100.115.92.0/23", "100.101.102.103/32")))
_STABLE_ID = re.compile(r"n[A-Za-z0-9]{8,24}CNTRL")


def _executable():
    # CSIDL_PROGRAM_FILES comes from Windows, not PATH or process environment.
    folder = ctypes.create_unicode_buffer(260)
    shell = ctypes.WinDLL("shell32.dll", winmode=0x800)
    if shell.SHGetFolderPathW(None, 0x26, None, 0, folder) != 0:
        raise OSError
    exe = Path(folder.value) / "Tailscale" / "tailscale.exe"
    if not exe.is_absolute() or not exe.is_file() or exe.resolve(strict=True) != exe:
        raise FileNotFoundError
    return exe


def _address(values):
    if not isinstance(values, list):
        raise ValueError
    found = None
    for value in values:
        if not isinstance(value, str) or "%" in value:
            raise ValueError
        ip = ip_address(value)
        if ip.version == 6:
            if ip.ipv4_mapped is not None:
                raise ValueError
            continue
        if (found or ip not in _POOL or ip in (_POOL.network_address, _POOL.broadcast_address)
                or any(ip in net for net in _RESERVED)):
            raise ValueError
        found = str(ip)
    if not found:
        raise ValueError
    return found


def valid_identity(address: str, node_id: str) -> bool:
    """Validate one stored endpoint. A current Snapshot still determines membership."""
    if not isinstance(node_id, str) or not _STABLE_ID.fullmatch(node_id):
        return False
    try:
        return _address([address]) == address
    except ValueError:
        return False


def _positive(value):
    return type(value) is int and 0 < value < 2**63


def _eligible(node, now):
    sharer = node.get("AltSharerUserID", 0)
    if (not _positive(node.get("UserID")) or not _positive(node.get("NodeID"))
            or not isinstance(node.get("ID"), str) or not _STABLE_ID.fullmatch(node["ID"])
            or node.get("InNetworkMap") is not True or type(node.get("Online")) is not bool
            or node.get("Expired", False) is not False or node.get("ShareeNode", False) is not False
            or node.get("Shared", False) is not False or node.get("Tags", []) != []
            or type(sharer) is not int or sharer != 0):
        return False
    # Tailscale omits KeyExpiry when key expiration is disabled.
    if "KeyExpiry" not in node:
        return True
    expiry = node["KeyExpiry"]
    if not isinstance(expiry, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?"
            r"(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])", expiry):
        return False
    try:
        return datetime.fromisoformat(expiry.replace("Z", "+00:00")) > now
    except ValueError:
        return False


def _snapshot(data):
    now = datetime.now(timezone.utc)
    if (not isinstance(data, dict) or data.get("BackendState") != "Running"
            or data.get("HaveNodeKey") is not True or data.get("TUN") is not True):
        raise RuntimeError("请登录并连接电脑上的 Tailscale。")
    local, peers = data.get("Self"), data.get("Peer")
    if (not isinstance(local, dict) or not isinstance(peers, dict)
            or not _eligible(local, now) or not local["Online"]):
        raise RuntimeError("请检查电脑的 Tailscale 连接和设备授权。")
    address = _address(local.get("TailscaleIPs"))
    if address != _address(data.get("TailscaleIPs")):
        raise ValueError

    # Never select an ambiguous identity, even if its duplicate belongs to
    # another user or another OS and would otherwise be filtered out.
    addresses = Counter([address])
    stable_ids = Counter([local["ID"]])
    numeric_ids = Counter([local["NodeID"]])
    candidates = []
    for peer in peers.values():
        if not isinstance(peer, dict):
            raise ValueError
        if isinstance(peer.get("ID"), str):
            stable_ids[peer["ID"]] += 1
        if _positive(peer.get("NodeID")):
            numeric_ids[peer["NodeID"]] += 1
        try:
            ip = _address(peer.get("TailscaleIPs"))
        except ValueError:
            continue
        addresses[ip] += 1
        if (_eligible(peer, now) and peer["UserID"] == local["UserID"]
                and peer.get("OS") in ("android", "Android")):
            candidates.append((ip, peer))
    if addresses[address] != 1 or stable_ids[local["ID"]] != 1 or numeric_ids[local["NodeID"]] != 1:
        raise RuntimeError("Tailscale 本机地址或设备标识重复。")
    phones = []
    for ip, peer in candidates:
        if addresses[ip] != 1 or stable_ids[peer["ID"]] != 1 or numeric_ids[peer["NodeID"]] != 1:
            continue
        name = peer.get("HostName")
        if not isinstance(name, str) or not name.isprintable() or not name.strip():
            name = "Android 手机"
        phones.append(Phone(ip, peer["ID"], name.strip()[:64], peer["Online"]))
    phones.sort(key=lambda item: (not item.online, item.name.casefold(), item.node_id))
    return Snapshot(address, local["ID"], tuple(phones))


def discover() -> Snapshot:
    """Return a fresh snapshot. Never log the JSON, peer details or CLI error output."""
    try:
        exe = _executable()
        result = subprocess.run([str(exe), "status", "--json"], cwd=exe.parent,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=6, check=True,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
        return _snapshot(json.loads(result.stdout.decode("utf-8-sig")))
    except FileNotFoundError:
        raise RuntimeError("未找到 Tailscale，请在电脑上安装。") from None
    except subprocess.TimeoutExpired:
        raise RuntimeError("读取 Tailscale 状态超时，请重试。") from None
    except (OSError, subprocess.SubprocessError, ValueError, RecursionError):
        raise RuntimeError("无法确认 Tailscale 状态，请检查电脑连接。") from None
