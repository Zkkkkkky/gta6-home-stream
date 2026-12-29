"""Exercise the actual Android policy with a synthetic monotonic clock and network."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
JAVA = ROOT / "android/src/com/limelight"


class NetworkPolicy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.java = shutil.which("java") or ROOT.parent / "串流项目/build/android-tools/jdk-17.0.21.1+2/bin/java.exe"
        if not Path(cls.java).is_file():
            raise unittest.SkipTest("Requires JDK 17")
        cls.classes = ""
        for name in ("RemoteQuality", "RemoteRecovery"):
            src = (JAVA / (name + ".java")).read_text(encoding="utf-8")
            cls.classes += src[src.index("public final class"):].replace("public final class", "final class")

    def exercise(self, body):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "NetworkTest.java"
            path.write_text("""
class NetworkTest {
    static void check(boolean ok) { if (!ok) throw new AssertionError(); }
    public static void main(String[] args) {
        RemoteQuality q = new RemoteQuality(8000, 0, true);
""" + body + """
    }
}
""" + self.classes, encoding="utf-8")
            subprocess.run([str(self.java), "-Dfile.encoding=UTF-8", "--source", "17", str(path)], check=True)

    def test_congestion_and_limits(self):
        self.exercise("""
        for (int i = 1; i <= 7; i++)
            check(q.sample(i*1000, 36, 3, 0, 7000, i <= 2 ? 0 : 45) == 0);
        check(q.warning() && q.sample(8000, 36, 3, 0, 7000, 45) == 5600);
        check(q.bitrate() == 8000 && q.nextBitrate() == 5600);
        RemoteQuality queue = new RemoteQuality(8000, 5600, true);
        queue.sample(1000, 30, 1, 0, 5500, 0);
        for (int i = 2; i < 8; i++) check(queue.sample(i*1000, 125, 21, 0, 5100, 0) == 0);
        check(queue.sample(8000, 125, 21, 0, 5100, 0) == 3920);
        for (int i = 9; i < 99; i++) check(queue.sample(i*1000, 35, 4, 0, 5100, 0) == 0);
        check(queue.nextBitrate() == 7000 && queue.bitrate() == 5600);
        for (RemoteQuality fixed : new RemoteQuality[]{new RemoteQuality(1500, 0, true),
                new RemoteQuality(8000, 2000, true), new RemoteQuality(8000, 3000, false)}) {
            for (int i = 1; i <= 25; i++) check(fixed.sample(i*1000, 140, 35, 75, 7000, 70) == 0);
            check(fixed.nextBitrate() == fixed.bitrate());
        }
        check(new RemoteQuality(8000, 3000, false).bitrate() == 8000);
        """)

    def test_transient_spikes_silence_and_missing_samples(self):
        self.exercise("""
        for (int i = 1; i <= 90; i++)
            check(q.sample(i*1000, 165, 25, 0, 7000, i%12 == 0 ? 90 : 0) == 0);
        check(!q.warning() && q.nextBitrate() == 8000);
        for (int i = 91; i < 100; i++) check(q.sample(i*1000, 300, 80, -1, 0, -1) == 0);
        for (int i = 100; i <= 104; i++) check(q.sample(i*1000, 300, 80, 80, 7000, 60) == 0);
        check(q.warning() && q.sample(104001, 300, 80, 80, 7000, 60) == 0);
        check(q.sample(110000, 300, 80, 80, 7000, 60) == 0 && !q.warning());
        q = new RemoteQuality(8000, 5600, true);
        for (int i = 1; i <= 100; i++) check(q.sample(i*1000, 45, 5, 0, 2000, -1) == 0);
        check(q.nextBitrate() == 5600);
        """)

    def test_recovery_budget_and_permanent_errors(self):
        self.exercise("""
        RemoteRecovery r = new RemoteRecovery();
        for (int code : new int[]{-1, -100, -101, 104, 110}) check(RemoteRecovery.isNetworkLoss(code));
        for (int code : new int[]{0, -103, -104, 401, 403}) check(!RemoteRecovery.isNetworkLoss(code));
        long t = 500;
        for (int ms : new int[]{1800,3500,6500,10000}) {
            check(r.retry(t, 1000, 8000, false) == ms);
            t += ms;
        }
        check(r.retry(t, 1000, 8000, false) == -1 && r.attempts() == 4);
        check(r.retry(t, 12000, 5600, true) == 1800 && r.cap() == 5600);
        check(r.retry(t + 89999, 60000, 3920, true) == -1 && r.cap() == 5600);
        check(r.retry(t + 90000, 60000, 3920, true) == 1800 && r.allowChangeAt() == Long.MAX_VALUE);
        check(r.retry(t + 200000, 60000, 2744, true) == -1);
        r.reset();
        check(r.allowChangeAt() == 0 && r.cap() == 0 && r.retry(1000,0,0,false) == 1800);
        check(!r.expired(50999) && r.expired(51000) && r.retry(50000,0,0,false) == -1);
        check(r.retry(53000,31000,0,false) == 1800 && r.attempts() == 1);
        """)
