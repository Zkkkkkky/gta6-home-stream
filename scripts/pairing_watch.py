"""Read-only detection of disconnected Sunshine PIN requests on the local PC."""
from collections import Counter
import ctypes as ct
from ipaddress import IPv4Address
from socket import ntohs
from time import monotonic


PORT = 47989
GRACE_SECONDS = 3.0
LISTEN = 2
# MIB_TCP_STATE_CLOSED, CLOSE_WAIT and TIME_WAIT. Old serverinfo requests
# can linger in TIME_WAIT long after a different PIN connection is closed.
DISCONNECTED = {1, 8, 11}


class _Row(ct.Structure):
    _fields_ = [
        ("state", ct.c_uint32), ("local", ct.c_ubyte * 4), ("local_port", ct.c_uint32),
        ("remote", ct.c_ubyte * 4), ("remote_port", ct.c_uint32),
    ]


class _Table(ct.Structure):
    _fields_ = [("count", ct.c_uint32), ("rows", _Row * 1)]


def _decode(buffer):
    offset = _Table.rows.offset
    count = ct.c_uint32.from_buffer(buffer).value
    if offset + count * ct.sizeof(_Row) > ct.sizeof(buffer):
        raise ValueError("Truncated TCP table")
    listeners, active = set(), set()
    for row in (_Row * count).from_buffer(buffer, offset):
        if ntohs(row.local_port & 0xffff) != PORT:
            continue
        if row.state == LISTEN:
            listeners.add(IPv4Address(bytes(row.local)))
        elif row.state not in DISCONNECTED:
            # All handshake, established, transitioning and unknown states
            # veto cleanup. An unidentifiable peer invalidates this sample.
            peer = IPv4Address(bytes(row.remote))
            if peer.is_unspecified or peer.is_multicast:
                raise ValueError("Unknown TCP peer")
            active.add(peer)
    return listeners, active


def _tcp_snapshot():
    get_table = ct.WinDLL("iphlpapi.dll", winmode=0x800).GetTcpTable
    get_table.argtypes = (ct.c_void_p, ct.POINTER(ct.c_uint32), ct.c_int)
    get_table.restype = ct.c_uint32
    size = ct.c_uint32()
    buffer = None
    # A connection may be added between sizing and reading the table.
    for _ in range(4):
        result = get_table(buffer, ct.byref(size), 0)
        if result == 0 and buffer is not None:
            return _decode(buffer)
        if result != 122 or size.value < _Table.rows.offset:  # ERROR_INSUFFICIENT_BUFFER
            raise OSError(result, "GetTcpTable failed")
        buffer = ct.create_string_buffer(size.value)
    raise OSError("TCP table kept changing")


class PairingWatch:
    """Call stale() once per successful poll, including polls with no requests."""

    def __init__(self):
        self._since = {}

    def stale(self, requests) -> list[dict]:
        previous, self._since = self._since, {}
        if not requests:
            return []
        try:
            keys = []
            for request in requests:
                source, identifier = request["address"], request["id"]
                if not isinstance(source, str) or type(identifier) not in (str, int) or not str(identifier).strip():
                    return []
                peer = IPv4Address(source)
                if peer.is_unspecified or peer.is_multicast or peer.is_reserved:
                    return []
                keys.append((peer, identifier))
            listeners, active = _tcp_snapshot()
            now = monotonic()
        except Exception:
            # An unreadable sample cannot establish that any phone disconnected.
            return []

        counts = Counter(peer for peer, _ in keys)
        ids = Counter(identifier for _, identifier in keys)
        candidates = []
        for item, key in zip(requests, keys):
            peer, identifier = key
            if counts[peer] != 1 or ids[identifier] != 1 or peer in active:
                continue
            if not any(addr.is_unspecified or addr.is_loopback == peer.is_loopback for addr in listeners):
                continue
            since = previous.get(key, now)
            self._since[key] = since
            if now - since >= GRACE_SECONDS:
                candidates.append(item)
        return candidates
