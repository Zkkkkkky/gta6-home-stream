"""Release hook checks in temporary directories, never the real household dashboard."""
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "android"))
import transfer


class ReleaseTransfer(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.shared = self.root / "公共中转站"
        self.shared.mkdir()
        self.mobile = self.root / "mobile"
        self.mobile.mkdir()
        self.config = self.root / "runtime/apk-transfer.json"
        self.config.parent.mkdir()
        self.update = self.mobile / "update.json"
        self.apk = self.mobile / "GTA6-Home.apk"
        self.release(b"build")
        self.configure(mode="shared", directory=str(self.shared))
        dashboard = patch.object(transfer, "check_shared")
        self.dashboard = dashboard.start()
        self.addCleanup(dashboard.stop)

    def configure(self, **settings):
        self.config.write_text(json.dumps(settings), encoding="utf-8")

    def release(self, contents):
        self.apk.write_bytes(contents)
        self.sha = hashlib.sha256(contents).hexdigest()
        self.meta = {"versionName": "2.3.2", "versionCode": 8, "size": len(contents),
                     "package": "cn.home.streamgateway", "sha256": self.sha, "signature": "test"}
        self.update.write_text(json.dumps(self.meta), encoding="utf-8")

    def publish(self):
        return transfer.deliver(self.root, self.sha.upper())

    def test_only_apk_idempotent_and_does_not_overwrite(self):
        mode, apk = self.publish()
        self.assertEqual(mode, "shared")
        self.assertEqual(apk.name, "GTA6-Home-2.3.2.apk")
        self.assertEqual(self.publish()[1], apk)
        self.assertEqual(list(self.shared.iterdir()), [apk])
        self.release(b"another build")
        _, other = self.publish()
        self.assertNotEqual(apk, other)
        self.assertEqual(other.read_bytes(), b"another build")
        self.assertEqual(apk.read_bytes(), b"build")
        self.assertEqual(len(list(self.shared.iterdir())), 2)

    def test_private_queue_never_falls_back_to_shared(self):
        self.configure(mode="personal")
        mode, apk = self.publish()
        self.assertEqual(mode, "personal")
        self.assertEqual(apk.parent, self.root / "runtime/transfer-outbox")
        self.assertEqual(apk.read_bytes(), self.apk.read_bytes())
        self.dashboard.assert_not_called()
        self.assertEqual(list(self.shared.iterdir()), [])

    def test_wrong_release_or_invalid_name(self):
        with self.assertRaises(ValueError):
            transfer.deliver(self.root, "0" * 64)
        for key, value in (("versionName", "../2"), ("package", "other"), ("size", 3),
                           ("versionName", "2.2-test"), ("signature", "")):
            self.update.write_text(json.dumps(dict(self.meta, **{key: value})), encoding="utf-8")
            with self.assertRaises(ValueError):
                self.publish()
        self.release(b"build")
        self.apk.write_bytes(b"wrong")
        with self.assertRaises(ValueError):
            self.publish()
        self.dashboard.assert_not_called()
        self.assertEqual(list(self.shared.iterdir()), [])

    def test_no_transfer_when_disabled_or_directory_wrong(self):
        self.dashboard.side_effect = ValueError("disabled")
        with self.assertRaises(ValueError):
            self.publish()
        self.configure(mode="shared", directory=str(self.root))
        with self.assertRaises(ValueError):
            self.publish()
        self.config.unlink()
        with self.assertRaises(FileNotFoundError):
            self.publish()
        self.assertEqual(list(self.shared.iterdir()), [])

    def test_build_publishes_only_after_official_release(self):
        script = (Path(transfer.__file__).parent / "build.ps1").read_text(encoding="utf-8")
        self.assertIn("if ($TestBaseline -and !$StageOnly)", script)
        self.assertEqual(script.count("android/transfer.py"), 1)
        publish = script.split("if (!$StageOnly) {", 1)[1].split("\n    }", 1)[0]
        self.assertLess(publish.index("Publish-ReleaseFile \"$stage/update.json\""),
                        publish.index("android/transfer.py"))
        self.assertIn("Test-Path -LiteralPath 'runtime/apk-transfer.json'", publish)


if __name__ == "__main__":
    unittest.main()
