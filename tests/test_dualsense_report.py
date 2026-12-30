"""Compile and check the Bluetooth trigger encoder offline, without a controller."""
import base64
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
import zlib


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "android/src/cn/home/streamgateway/DualSenseReport.java"
JDK = ROOT.parent / "串流项目/build/android-tools/jdk-17.0.21.1+2/bin"
MODES = ("OFF", "LEFT", "RIGHT", "BOTH")
SEQUENCES = (*range(33), 2147483647, -2147483648, -1)

# Independent effect vectors from SicarioGaming/Starwire v0.3.0,
# DualSenseTriggerEffectTest: off(), feedback(3, 4), weapon(4, 6, 3).
RELEASE = bytes.fromhex("05 00 00 00 00 00 00 00 00 00 00")
RESISTANCE = bytes.fromhex("21 f8 03 00 b6 6d 1b 00 00 00 00")
CLICK = bytes.fromhex("25 50 00 02 00 00 00 00 00 00 00")
VIBRATION = bytes.fromhex("26 00 03 00 00 00 3f 00 00 0a 00")
BLANK = bytes(11)

PROBE = """
package cn.home.streamgateway;
import java.util.Base64;
import static cn.home.streamgateway.DualSenseReport.*;

public class ReportProbe {
    static byte[] read(String text) {
        return text.equals("-") ? null : Base64.getDecoder().decode(text);
    }

    public static void main(String[] args) throws Exception {
        if (args[0].equals("game")) {
            java.io.BufferedReader in = new java.io.BufferedReader(new java.io.InputStreamReader(System.in));
            String line;
            while ((line = in.readLine()) != null) {
                String[] row = line.split(" ", -1);
                byte[] report = buildGame(Integer.parseInt(row[0]), Integer.parseInt(row[1]),
                        Integer.parseInt(row[2]), read(row[4]), read(row[5]), Integer.parseInt(row[3]));
                System.out.println(report == null ? "-" : Base64.getEncoder().encodeToString(report));
            }
            return;
        }
        for (int bad : new int[] {Integer.MIN_VALUE, -1, 4, 255, Integer.MAX_VALUE}) {
            try {
                build(bad, 0);
                throw new AssertionError("Unexpected mode accepted: " + bad);
            } catch (IllegalArgumentException expected) {}
        }
        for (int mode : new int[] {OFF, LEFT, RIGHT, BOTH}) {
            for (String arg : args) {
                byte[] bytes = build(mode, Integer.parseInt(arg));
                System.out.println(Base64.getEncoder().encodeToString(bytes));
                java.util.Arrays.fill(bytes, (byte) 0xff);
            }
        }
    }
}
"""


class DualSenseReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        suffix = ".exe" if os.name == "nt" else ""
        javac = JDK / ("javac" + suffix)
        if not javac.is_file():
            compiler = shutil.which(javac.name)
            if not compiler:
                raise unittest.SkipTest("A JDK is required for the offline report tests")
            javac = Path(compiler)
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.stage = Path(tmp.name)
        probe = cls.stage / "ReportProbe.java"
        probe.write_text(PROBE, encoding="utf-8")
        subprocess.run([javac, "--release", "8", "-proc:none", "-encoding", "UTF-8",
                        "-d", cls.stage, SOURCE, probe], cwd=cls.stage, check=True, timeout=30)
        cls.command = [javac.with_name("java" + suffix), "-cp", cls.stage, "cn.home.streamgateway.ReportProbe"]
        result = subprocess.run([*cls.command, *map(str, SEQUENCES)], cwd=cls.stage, check=True,
                                stdout=subprocess.PIPE, timeout=10)
        keys = ((mode, seq) for mode in MODES for seq in SEQUENCES)
        cls.reports = dict(zip(keys, map(base64.b64decode, result.stdout.splitlines()), strict=True))

    def test_effect_blocks_and_untouched_fields(self):
        # R2 precedes L2. Check the entire frame including zeroed audio, rumble,
        # lightbar, power, and reserved fields. CRC values computed separately with zlib.
        for seq, (mode, right, left, checksum) in enumerate((
                ("OFF", RELEASE, RELEASE, "e6958432"),
                ("LEFT", RELEASE, RESISTANCE, "af6a56fa"),
                ("RIGHT", RESISTANCE, RELEASE, "c0a660b5"),
                ("BOTH", CLICK, CLICK, "7f41cbf4"))):
            with self.subTest(mode=mode):
                header = bytes([0x31, seq << 4, 0x10, 0x0c])
                expected = header + bytes(9) + right + left + bytes(39) + bytes.fromhex(checksum)
                self.assertEqual(self.reports[mode, seq], expected)

    def test_counter_wrap_and_output_crc(self):
        for (mode, seq), report in self.reports.items():
            with self.subTest(mode=mode, sequence=seq):
                self.assertEqual(len(report), 78)
                self.assertEqual(report[1], (seq % 16) << 4)
                self.assertEqual(report[2:74], self.reports[mode, 0][2:74])
                crc = zlib.crc32(b"\xa2" + report[:74])
                self.assertEqual(report[74:], crc.to_bytes(4, "little"))

    def check_game(self, cases):
        def encode(parameters):
            return "-" if parameters is None else base64.b64encode(parameters).decode("ascii")

        rows = [f"{flags} {lt} {rt} {seq} {encode(left)} {encode(right)}\n"
                for seq, (flags, lt, rt, left, right, *_) in enumerate(cases)]
        result = subprocess.run([*self.command, "game"], cwd=self.stage, input="".join(rows).encode("ascii"),
                                check=True, stdout=subprocess.PIPE, timeout=10)
        for seq, (case, line) in enumerate(zip(cases, result.stdout.splitlines(), strict=True)):
            flags, lt, rt, _, _, r2, l2 = case
            with self.subTest(i=seq, flags=flags, left_type=lt, right_type=rt):
                if r2 is None and l2 is None:
                    self.assertEqual(line, b"-")
                    continue
                header = bytes([0x31, (seq % 16) << 4, 0x10, flags & 0x0c])
                body = header + bytes(9) + r2 + l2 + bytes(39)
                crc = zlib.crc32(b"\xa2" + body).to_bytes(4, "little")
                self.assertEqual(base64.b64decode(line), body + crc)

    def test_game_updates_preserve_unselected_trigger(self):
        # Moonlight parameters are L2, R2. Output reports are R2, L2.
        left, right = RESISTANCE[1:], CLICK[1:]
        self.check_game([
            (0x0c, 0x21, 0x25, left, right, CLICK, RESISTANCE),
            (0x04, 0x21, 0x25, left, right, CLICK, BLANK),
            (0x08, 0x21, 0x25, left, right, BLANK, RESISTANCE),
            (0xff, 0x26, 0x05, VIBRATION[1:], bytes([255]) * 10, RELEASE, VIBRATION),
            (0x08, 0x05, 0xfc, None, None, BLANK, RELEASE),
            (0x04, 0xfc, 0x26, None, VIBRATION[1:], VIBRATION, BLANK),
            *[(flags, 0x21, 0x25, left, right, None, None) for flags in (0, 0xf3, -1, 268)],
        ])

    def test_game_accepts_ten_zone_strengths_and_weapon_boundaries(self):
        cases = []
        for zone in range(10):
            for strength in (1, 8):
                mask = (1 << zone).to_bytes(2, "little")
                levels = ((strength - 1) << (zone * 3)).to_bytes(4, "little")
                left = mask + levels + bytes(4)
                right = mask + levels + bytes([0, 0, 255, 0])
                cases.append((12, 0x21, 0x26, left, right, b"\x26" + right, b"\x21" + left))
        for start, end, force in ((2, 3, 0), (7, 8, 7), (2, 8, 7)):
            weapon = ((1 << start) | (1 << end)).to_bytes(2, "little") + bytes([force]) + bytes(7)
            cases.append((4, 0, 0x25, None, weapon, b"\x25" + weapon, BLANK))
        self.check_game(cases)

    def test_game_releases_only_invalid_side(self):
        invalid = [(mode, RESISTANCE[1:]) for mode in (*range(256), -223, 289)
                   if mode not in (0x21, 0x25, 0x26)]
        for sample in (RESISTANCE, CLICK, VIBRATION):
            invalid.extend((sample[0], params) for params in (None, b"", sample[1:-1], sample))
            # Nonzero reserved bytes must never reach the pad.
            start = 4 if sample == CLICK else 7
            for pos in range(start, 11):
                if sample == VIBRATION and pos == 9:
                    continue
                params = bytearray(sample[1:])
                params[pos - 1] = 1
                invalid.append((sample[0], params))
        invalid.extend([
            (0x21, bytes(10)),                               # no active zones
            (0x21, bytes([1, 4]) + bytes(8)),               # zone mask overflow
            (0x21, bytes([1, 0, 8]) + bytes(7)),            # level on an inactive zone
            (0x21, bytes([255, 3, 0, 0, 0, 64]) + bytes(4)),  # 31st level bit
            (0x26, RESISTANCE[1:]),                         # zero frequency
            (0x25, bytes([0x50, 0, 8]) + bytes(7)),         # force overflow
            *[(0x25, mask.to_bytes(2, "little") + bytes(8))
              for mask in (0, 4, 0x06, 0x0f, 0x1c, 0x204, 0x804)],
        ])
        self.check_game([(12, mode, 0x25, params, CLICK[1:], CLICK, RELEASE)
                         for mode, params in invalid])


if __name__ == "__main__":
    unittest.main()
