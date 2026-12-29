"""Passive path and throughput of one authorized Android peer. No probes or Tk."""
from dataclasses import dataclass
import json
import subprocess
import time

import tailnet


@dataclass(frozen=True, slots=True)
class PathSample:
    kind: str
    tx_mbps: float | None = None
    online: bool | None = None

    @property
    def interval(self):
        """Recommended delay in seconds before the next local status query."""
        return {"disabled": 90, "offline": 25, "idle": 12, "unknown": 15}.get(self.kind, 2)

    def label(self):
        if self.kind == "disabled":
            return "异地串流未启用"
        if self.kind == "unknown":
            return "Tailscale 路径无法确认，请核对异地串流设置"
        names = {"direct": "直连", "peer-relay": "设备中继 Peer Relay", "derp": "DERP 中继",
                 "idle": "空闲", "offline": "手机离线"}
        path = "Tailscale   " + names[self.kind]
        if self.kind in ("idle", "offline"):
            return path
        if self.online is False:
            path += "（控制端离线）"
        rate = self.tx_mbps
        if rate is None:
            value = "采样中"
        elif 0 < rate < 0.01:
            value = "<0.01 Mbps"
        else:
            value = f"{rate:.2f} Mbps"
        return f"{path}    ·    到手机的总出站速率  {value}"


def _kind(peer):
    # Match tailscale/cmd/tailscale/cli/status.go. Relay is often populated even
    # for direct or idle peers. Online describes control connectivity, not traffic.
    active = peer.get("Active")
    if type(active) is not bool:
        return "unknown"
    if not active:
        return "idle" if peer["Online"] else "offline"
    for field, kind in (("CurAddr", "direct"), ("PeerRelay", "peer-relay"), ("Relay", "derp")):
        value = peer.get(field, "")
        if not isinstance(value, str) or value.strip() != value:
            return "unknown"
        if value:
            return kind
    return "unknown"


def _read_peer(computer, phone):
    exe = tailnet._executable()
    result = subprocess.run([str(exe), "status", "--json"], cwd=exe.parent, check=True,
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=5,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
    data = json.loads(result.stdout.decode("utf-8-sig"))
    # Use the same snapshot for identity and counters to avoid mismatched samples.
    snapshot = tailnet._snapshot(data)
    if snapshot.address != computer:
        raise ValueError
    selected = next((p for p in snapshot.phones if p.address == phone), None)
    if selected is None:
        raise ValueError
    peer = next(p for p in data["Peer"].values() if p.get("ID") == selected.node_id)
    return (snapshot.node_id, selected.node_id), _kind(peer), selected.online, peer.get("TxBytes")


class PathMonitor:
    """Keep one instance per consumer and call sample() serially on a worker.

    status supplies enabled, computer and phone from the verified Windows policy.
    That policy only stores IPs. Pin both node IDs on first use until the selected
    endpoints change or a fresh monitor is explicitly created after authorization.
    No raw status data, names or endpoint addresses are exposed by PathSample.
    """
    def __init__(self):
        self._addresses = self._ids = self._previous = None

    def _unknown(self):
        self._previous = None
        return PathSample("unknown")

    def sample(self, status, network=None, phone=None):
        """Optional network and phone are a tailnet.Snapshot and its selected Phone."""
        if status is None:
            return self._unknown()
        if status.enabled is False:
            self._addresses = self._ids = self._previous = None
            return PathSample("disabled")
        if status.enabled is not True or not status.computer or not status.phone:
            return self._unknown()
        addresses = status.computer, status.phone
        if network is not None or phone is not None:
            if (network is None or phone is None or addresses != (network.address, phone.address)
                    or not any((p.address, p.node_id) == (phone.address, phone.node_id)
                               for p in network.phones)):
                return self._unknown()
        if addresses != self._addresses:
            self._addresses, self._ids, self._previous = addresses, None, None
        try:
            ids, kind, online, tx = _read_peer(*addresses)
        except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError, RuntimeError):
            return self._unknown()
        if ((self._ids is not None and self._ids != ids)
                or (network is not None and ids != (network.node_id, phone.node_id))):
            return self._unknown()
        self._ids = ids
        if kind == "unknown":
            return self._unknown()
        if kind in ("idle", "offline") or type(tx) is not int or not 0 <= tx < 2**63:
            self._previous = None
            return PathSample(kind, online=online)
        now = time.monotonic()
        rate = None
        if self._previous is not None:
            then, previous = self._previous
            elapsed = now - then
            # First sample, daemon counter reset, a suspended PC or duplicate reads
            # must not turn into an apparent burst. Mbps is decimal megabits/s.
            if 0.5 <= elapsed <= 12 and tx >= previous:
                rate = (tx - previous) * 8 / elapsed / 1_000_000
        self._previous = now, tx
        return PathSample(kind, rate, online)
