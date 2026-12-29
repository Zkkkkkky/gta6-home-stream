"""Deliver only a verified mobile release, with explicit per-PC opt-in."""
import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile


def regular(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(f"需要独立的普通文件：{path.name}")
    return info


def digest(path):
    regular(path)
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def check_shared():
    conn = http.client.HTTPConnection("127.0.0.1", 8765, timeout=4)
    try:
        conn.request("GET", "/api/health")
        res = conn.getresponse()
        if (res.status != 200 or res.getheader("X-Household-Transfers") != "1"
                or res.getheader("X-Household-Shared-Transfers") != "1"):
            raise ValueError("家庭管家公共中转站未就绪。请检查开关和公共文件夹。")
        status = json.loads(res.read(4096))
        if status.get("service") != "household-dashboard" or status.get("status") != "ok":
            raise ValueError("未能确认本机家庭管家看板。")
    finally:
        conn.close()


def deliver(root, expected):
    config = root / "runtime/apk-transfer.json"
    regular(config)
    settings = json.loads(config.read_text(encoding="utf-8-sig"))
    source = root / "mobile/GTA6-Home.apk"
    manifest = root / "mobile/update.json"
    regular(manifest)
    data = json.loads(manifest.read_text(encoding="utf-8-sig"))
    version = data["versionName"]
    if (data["package"] != "cn.home.streamgateway"
            or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,3}", version)
            or type(data["versionCode"]) is not int or data["versionCode"] <= 0
            or not data["signature"] or data["size"] != regular(source).st_size
            or data["sha256"] != expected.lower() or digest(source) != data["sha256"]):
        raise ValueError("发布信息或 APK 不匹配，停止中转。")

    if settings == {"mode": "personal"}:
        # The personal account requires the signed-in dashboard. This is a local queue only.
        target = root / "runtime/transfer-outbox"
        target.mkdir(exist_ok=True)
    elif settings.get("mode") == "shared":
        target = Path(settings["directory"])
        if not target.is_absolute() or str(target).startswith(("//", "\\\\")) or target.name != "公共中转站":
            raise ValueError("只允许家庭管家的本地公共中转站目录。")
        check_shared()
    else:
        raise ValueError("未知的中转模式。")
    if not target.is_dir() or target.resolve(strict=True) != target.absolute():
        raise ValueError("中转目录缺失或包含链接。")
    # Preserve older versions and never replace a pre-existing file with different bytes.
    name = f"GTA6-Home-{version}"
    out = target / (name + ".apk")
    if os.path.lexists(out) and digest(out) != data["sha256"]:
        out = target / f"{name}-{data['sha256'][:12]}.apk"
    if not os.path.lexists(out):
        tmp = tempfile.NamedTemporaryFile(dir=target, prefix=".stream-", delete=False)
        temp = Path(tmp.name)
        try:
            with tmp, source.open("rb") as src:
                shutil.copyfileobj(src, tmp)
            if digest(temp) != data["sha256"]:
                raise ValueError("复制校验失败。")
            if os.name == "nt":
                temp.rename(out)  # On Windows this refuses an existing destination.
            else:
                os.link(temp, out)
        finally:
            temp.unlink(missing_ok=True)
    if digest(out) != data["sha256"]:
        raise ValueError("中转文件与发布包不一致，已保留原文件。")
    return settings["mode"], out


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("sha256", help="SHA-256 from the verified release build")
    try:
        mode, path = deliver(Path(__file__).resolve().parents[1], args.parse_args().sha256)
    except (OSError, KeyError, TypeError, ValueError, http.client.HTTPException) as exc:
        raise SystemExit(f"本机 mobile 已发布，中转失败。请排除故障后单独重试中转。{exc}") from None
    if mode == "personal":
        print(f"待上传到家庭管家「我的文件」，需通过已登录的看板完成上传：{path}")
    else:
        print(f"已核对公共中转站安装包：{path}")
