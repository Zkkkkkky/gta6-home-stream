"""Read the local Tailscale packet filter. Retain only missing stream ports."""
from ipaddress import IPv4Address, ip_network
import json
import subprocess

import tailnet


REQUIRED = {(6, 47984): "tcp:47984", (6, 48010): "tcp:48010",
            (17, 47998): "udp:47998", (17, 47999): "udp:47999", (17, 48000): "udp:48000"}


def _fields(obj, allowed=None):
    if not isinstance(obj, dict):
        raise ValueError
    fields = {key.lower(): value for key, value in obj.items()}
    if len(fields) != len(obj) or (allowed is not None and fields.keys() - allowed):
        raise ValueError
    return fields


def _prefix(value):
    if not isinstance(value, str) or "/" not in value or "%" in value:
        raise ValueError
    return ip_network(value)


def _missing(data, source, target):
    """Mirror tailscale/wgengine/filter/match.go for an IPv4 source and destination."""
    rules = _fields(data)["packetfilter"]
    if not isinstance(rules, list):
        raise ValueError
    allowed, possible = set(), set()
    for entry in rules:
        rule = _fields(entry, {"ipproto", "srcs", "dsts", "srccaps", "caps"})
        protocols, sources, destinations = rule["ipproto"], rule["srcs"], rule["dsts"]
        caps, src_caps = rule.get("caps"), rule.get("srccaps")
        if ((caps is not None and not isinstance(caps, list))
                or (src_caps is not None and not isinstance(src_caps, list))):
            raise ValueError
        if caps and destinations in (None, []):
            continue  # App capabilities alone never authorize a TCP or UDP port.
        if sources is None and src_caps:
            sources = []
        if (not isinstance(protocols, list) or not isinstance(sources, list)
                or not isinstance(destinations, list)
                or any(type(p) is not int or not 0 <= p <= 255 for p in protocols)):
            raise ValueError
        networks = [_prefix(value) for value in sources]
        matches = any(source in net for net in networks)
        for item in destinations:
            dst = _fields(item, {"net", "ports"})
            ports = _fields(dst["ports"], {"first", "last"})
            first, last = ports["first"], ports["last"]
            if type(first) is not int or type(last) is not int or not 0 <= first <= last <= 65535:
                raise ValueError
            if target not in _prefix(dst["net"]) or not (matches or src_caps):
                continue
            # A capability could grant extra access. Do not guess when it is decisive.
            found = allowed if matches else possible
            found.update(name for (proto, port), name in REQUIRED.items()
                         if proto in protocols and first <= port <= last)
    if possible - allowed:
        return None
    return tuple(name for name in REQUIRED.values() if name not in allowed)


def _same_device(first, second):
    return first.address == second.address and first.node_id == second.node_id


def _valid(network, phone):
    return (network and phone and any(_same_device(peer, phone) for peer in network.phones)
            and phone.address != network.address and phone.node_id != network.node_id
            and tailnet.valid_identity(phone.address, phone.node_id)
            and tailnet.valid_identity(network.address, network.node_id))


def _still_current(network, phone):
    # discover() also excludes expired, shared, ambiguous and other-account nodes.
    current = tailnet.discover()
    return current and _same_device(network, current) and _valid(current, phone)


def check(network, phone):
    """None means unknown. An empty tuple means the filter permits all five ports."""
    if not _valid(network, phone):
        return None
    try:
        if not _still_current(network, phone):
            return None
        exe = tailnet._executable()
        out = subprocess.run([str(exe), "debug", "netmap"], cwd=exe.parent,
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, timeout=6, check=True,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
        missing = _missing(json.loads(out.stdout.decode("utf-8-sig")),
                           IPv4Address(phone.address), IPv4Address(network.address))
        # Account or device changes may race the separate netmap command.
        return missing if missing is not None and _still_current(network, phone) else None
    except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError, RuntimeError):
        return None  # No raw CLI output, netmap details or exception strings cross into the UI.


def grant(network, phone, missing):
    """Return one grants array element, scoped to the chosen pair and missing ports."""
    if not _valid(network, phone) or not missing or set(missing) - set(REQUIRED.values()):
        raise ValueError("请先刷新并确认所选手机的专网端口。")
    return json.dumps({"src": [phone.address], "dst": [network.address],
                       "ip": [name for name in REQUIRED.values() if name in missing]}, indent=2)
