"""Offline host and monitor identity checks. No API calls or changes to real displays."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
with patch.dict(os.environ, LOCALAPPDATA="mock-user", SystemRoot="mock-os"):
    import host
    import display_target

GUID = "{7644f49d-d4fc-4634-928c-d521e8854405}"
PATH = r"\\?\DISPLAY#MTT1337#fixture#{e6f07b5f-ee97-4a90-b076-33f57bf4eaa7}"
BINDING = dict(device_id=GUID, monitor_device_path=PATH)
VIRTUAL = dict(**BINDING, display_name=r"\\.\DISPLAY3",
               info=dict(primary=False, origin_point=dict(x=1920, y=0),
                         resolution=dict(width=3840, height=2160)))
PHYSICAL = dict(device_id="{10000000-0000-0000-0000-000000000000}", display_name=r"\\.\DISPLAY1",
                monitor_device_path="physical", info={"primary": True})
NATIVE = [dict(name=PHYSICAL["display_name"], path="physical", primary=True, x=0, y=0, width=1920, height=1080,
               adapter="Physical", hardware="PCI"),
          dict(name=VIRTUAL["display_name"], path=PATH, primary=False, x=1920, y=0, width=3840, height=2160,
               adapter="Virtual Display Driver", hardware=r"ROOT\MttVDD")]
DEVICES = [PHYSICAL, VIRTUAL]


class DedicatedTests(unittest.TestCase):
    def test_bind_while_stopped_and_return_to_standard_screen(self):
        with TemporaryDirectory() as d, patch.object(host, "CONFIG", Path(d)), \
                patch.object(host, "running", return_value=False), \
                patch.object(display_target.display_identity, "enumerate_displays", return_value=NATIVE):
            root = Path(d)
            (root / "home-vibepollo").write_text("2.18.9")
            host.write_config()
            files = [root / name for name in ("apps.json", "sunshine.conf")]
            previous = [file.read_bytes() for file in files]
            self.assertIsNone(host.game_display())
            host.bind_display(json.dumps(BINDING))
            self.assertEqual(host.game_display(), BINDING)
            self.assertEqual(json.loads(files[0].read_bytes())["apps"][0]["display-output"], GUID)
            self.assertIn("output_name = " + GUID, files[1].read_text())
            host.bind_display(json.dumps(BINDING))
            (root / "home-display.json").rename(root / "home-display.off")
            host.write_config()
            self.assertIsNone(host.game_display())
            self.assertEqual([file.read_bytes() for file in files], previous)

    def test_bad_binding_never_changes_current_config(self):
        with TemporaryDirectory() as d, patch.object(host, "CONFIG", Path(d)), \
                patch.object(host, "running", return_value=False) as running, \
                patch.object(display_target.display_identity, "enumerate_displays", return_value=NATIVE):
            root = Path(d)
            marker = root / "home-display.json"
            (root / "home-vibepollo").write_text("2.18.9")
            host.write_config()
            files = [root / name for name in ("apps.json", "sunshine.conf")]
            previous = [file.read_bytes() for file in files]
            for active, binding in [(True, BINDING), (False, {}),
                                    (False, dict(BINDING, monitor_device_path=PATH.replace("fixture", "missing")))]:
                running.return_value = active
                with self.assertRaises(RuntimeError):
                    host.bind_display(json.dumps(binding))
                self.assertFalse(marker.exists())
                self.assertEqual([file.read_bytes() for file in files], previous)

            host.bind_display(json.dumps(BINDING))
            other = dict(BINDING, device_id=PHYSICAL["device_id"])
            with self.assertRaises(RuntimeError):
                host.bind_display(json.dumps(other))
            self.assertEqual(host.game_display(), BINDING)
            self.assertIn("output_name = " + GUID, files[1].read_text())

    def test_bind_by_driver_and_both_identifiers(self):
        self.assertEqual(display_target.bind_candidate(DEVICES, NATIVE), BINDING)
        for bad in ([PHYSICAL], [VIRTUAL], DEVICES + [VIRTUAL], [PHYSICAL, dict(VIRTUAL, info=None)],
                    [PHYSICAL, dict(VIRTUAL, display_name=r"\\.\DISPLAY1")],
                    [PHYSICAL, dict(VIRTUAL, display_name=r"\\.\DISPLAY4")]):
            with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                display_target.bind_candidate(bad, NATIVE)

    def test_reject_stale_identifiers(self):
        for wrong in (dict(VIRTUAL, device_id=PHYSICAL["device_id"]),
                      dict(VIRTUAL, monitor_device_path="different")):
            with self.assertRaises(RuntimeError):
                display_target.match([PHYSICAL, wrong], BINDING)

    def test_dual_binding_and_synchronous_check(self):
        with TemporaryDirectory() as d, patch.object(host, "CONFIG", Path(d)):
            root = Path(d)
            (root / "home-display.json").write_text(json.dumps(BINDING))
            with self.assertRaises(RuntimeError):
                host.write_config()
            (root / "home-vibepollo").write_text("2.18.9")
            host.write_config()
            app = json.loads((root / "apps.json").read_bytes())["apps"][0]
            self.assertEqual(app["display-output"], GUID)
            self.assertFalse(app["virtual-screen"])
            self.assertFalse(app["virtual-display"])
            self.assertIn("Check-GameDisplay.ps1", app["prep-cmd"][0]["do"])
            self.assertFalse(app["prep-cmd"][0]["elevated"])
            profile = (root / "sunshine.conf").read_text()
            self.assertEqual(profile.count("output_name"), 1)
            self.assertIn("output_name = " + GUID, profile)
            self.assertIn("gamepad = vhf", profile.splitlines())
            self.assertNotIn("DISPLAY3", profile)

    def test_malformed_binding_never_falls_back(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "home-display.json"
            self.assertIsNone(display_target.read(path.parent))
            for data in (None, {}, dict(BINDING, device_id=GUID + "\nupnp = enabled"),
                         dict(BINDING, monitor_device_path=""), dict(BINDING, device_id="{00000000-0000-0000-0000-000000000000}")):
                path.write_text(json.dumps(data))
                with self.assertRaises(RuntimeError):
                    display_target.read(path.parent)

    def test_client_overrides_are_rejected(self):
        responses = {"config": dict(output_name=GUID, capture="ddx", virtual_display_mode="disabled",
                                    dd_configuration_option="disabled"),
                     "display-devices": DEVICES, "clients/list": {"named_certs": [{}]}}
        with patch.object(display_target.display_identity, "enumerate_displays", return_value=NATIVE):
            check = lambda: display_target.check_host(responses.__getitem__, BINDING)
            self.assertEqual(check(), VIRTUAL)
            for override in ({"output_name_override": "other"}, {"always_use_virtual_display": True},
                             {"config_overrides": {"output_name": ""}}):
                responses["clients/list"]["named_certs"] = [override]
                with self.assertRaises(RuntimeError):
                    check()
