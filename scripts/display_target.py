"""Identity binding for the optional, independently installed game display."""
from pathlib import Path
import json
import re
import uuid
import display_identity


def read(config: Path):
    file = config / "home-display.json"
    try:
        content = file.read_text("utf-8-sig")
    except FileNotFoundError:
        return None
    return parse(content)


def parse(content):
    try:
        raw = json.loads(content)
        identifier = "{" + str(uuid.UUID(raw["device_id"])) + "}"
        monitor = raw["monitor_device_path"]
        if (not isinstance(monitor, str) or not uuid.UUID(identifier).int or identifier != raw["device_id"].lower()
                or not re.fullmatch(r"\\\\\?\\DISPLAY#[^\\\r\n]+#[^\\\r\n]+#\{[a-fA-F0-9-]{36}\}", monitor, re.I)):
            raise ValueError()
    except (ValueError, KeyError, TypeError, AttributeError):
        raise RuntimeError("独立屏配置不完整，已阻止串流") from None
    return {"device_id": identifier, "monitor_device_path": monitor}


def bind_candidate(rows, active):
    """Pair the stable Vibepollo UUID with the Windows monitor interface."""
    candidates = []
    for row in rows:
        path = row.get("monitor_device_path")
        screen = display_identity.find_virtual_display(path, active)
        if not screen:
            continue
        target = {"device_id": "{" + str(uuid.UUID(row["device_id"])) + "}", "monitor_device_path": path}
        check_windows(match(rows, target), target, active)
        candidates.append(target)
    if len(candidates) != 1:
        raise RuntimeError("需要且只能有一块已扩展的 MttVDD 虚拟屏")
    return candidates[0]


def check_windows(selected, target, active=None):
    screen = display_identity.find_virtual_display(target["monitor_device_path"], active)
    info = selected["info"]
    if (not screen or selected["display_name"].casefold() != screen["name"].casefold()
            or info.get("origin_point") != {"x": screen["x"], "y": screen["y"]}
            or info.get("resolution") != {"width": screen["width"], "height": screen["height"]}):
        raise RuntimeError("Windows 和串流主机的虚拟屏身份或位置不一致")


def match(rows, target):
    """Do not accept an inactive output, stale alias, clone, or primary monitor."""
    if not isinstance(rows, list):
        raise RuntimeError("未能获取主机显示设备")
    matches = [row for row in rows if row.get("device_id", "").lower() == target["device_id"]
               or row.get("monitor_device_path", "").lower() == target["monitor_device_path"].lower()]
    if len(matches) != 1:
        raise RuntimeError("专用虚拟屏未连接或设备身份不唯一")
    selected = matches[0]
    if (selected.get("device_id", "").lower() != target["device_id"]
            or selected.get("monitor_device_path", "").lower() != target["monitor_device_path"].lower()
            or not selected.get("display_name") or (selected.get("info") or {}).get("primary") is not False
            or not any((r.get("info") or {}).get("primary") is True for r in rows)
            or any(r is not selected and r.get("display_name") == selected["display_name"] for r in rows)):
        raise RuntimeError("虚拟屏身份、主屏或扩展模式不符合要求")
    return selected


def check_host(api, target):
    selected = match(api("display-devices"), target)
    check_windows(selected, target)
    cfg = api("config")
    if (cfg.get("output_name", "").lower() != target["device_id"] or cfg.get("capture") != "ddx"
            or cfg.get("virtual_display_mode") != "disabled" or cfg.get("dd_configuration_option") != "disabled"):
        raise RuntimeError("主机选屏配置不匹配，需重新启动串流主机")
    check_overrides(api("clients/list")["named_certs"], target)
    return selected


def check_overrides(clients, target):
    for client in clients:
        overrides = client.get("config_overrides") or {}
        if ((client.get("output_name_override") or "").lower() not in ("", target["device_id"])
                or client.get("always_use_virtual_display") or client.get("virtual_display_mode") not in (None, "", "disabled")
                or {"output_name", "virtual_display_mode", "display_output"} & overrides.keys()):
            raise RuntimeError("已配对设备有单独的选屏设置，请先取消该覆盖")
