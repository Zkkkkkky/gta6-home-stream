"""Offline checks for remote statistics, using the unmodified Moonlight 12.2 archive."""

from pathlib import Path
import runpy
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "android/src/com/limelight/RemoteStats.java"
STATS = SOURCE.read_text(encoding="utf-8")
PATCH = ROOT / "android/patch_stats.py"


def section(first, end):
    start = STATS.index(first)
    return STATS[start:STATS.index(end, start)]


class RemoteStatsTests(unittest.TestCase):
    def test_decoder_and_game_hooks(self):
        renderer = "binding/video/MediaCodecDecoderRenderer.java"
        prefix = "moonlight-android-12.2/app/src/main/java/com/limelight/"
        with TemporaryDirectory() as tmp, ZipFile(ROOT / "source/moonlight-android-12.2-full.zip") as source:
            java = Path(tmp)
            for file in (renderer, "Game.java"):
                path = java / file
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(source.read(prefix + file))

            def modify(file, changes):
                path = java / file
                text = path.read_text(encoding="utf-8")
                for before, after in changes:
                    self.assertEqual(text.count(before), 1, before)
                    text = text.replace(before, after)
                path.write_text(text, encoding="utf-8")

            runpy.run_path(str(PATCH))["apply"](java, modify)
            game = (java / "Game.java").read_text(encoding="utf-8")
            decoder = (java / renderer).read_text(encoding="utf-8")
        self.assertEqual(decoder.count("meter.recordVideo("), 1)
        self.assertIn("frameNumber, decodeUnitLength, decodeUnitType == MoonBridge.BUFFER_TYPE_PICDATA", decoder)
        self.assertLess(decoder.index("meter.recordVideo("), decoder.index("if (prefs.enablePerfOverlay)"))
        self.assertIn("volatile com.limelight.RemoteStats", decoder)
        self.assertIn("if (HomeStream.isRemoteAddress(getIntent().getStringExtra(EXTRA_HOST)))", game)
        self.assertIn("this::onRemoteSample", game)
        self.assertIn('getIntent().getBooleanExtra("remoteStats", true)', game)
        self.assertLess(game.index("performanceOverlayView.setVisibility(View.VISIBLE)"),
                        game.index("new RemoteStats("))
        self.assertIn("void showRemoteNotice(String text)", game)
        self.assertIn("decoderRenderer.setRemoteStats(null)", game)
        self.assertIn("remoteStats.setHidden(true)", game)
        self.assertIn("remoteStats.setHidden(false)", game)
        self.assertIn("else performanceOverlayView.setText(text);", game)
        self.assertLess(game.index("stopRemoteStats();", game.index("private void stopConnection()")),
                        game.index("conn.stop();", game.index("private void stopConnection()")))

    def test_main_thread_and_display(self):
        self.assertIn("new Handler(Looper.getMainLooper())", STATS)
        self.assertIn("main.removeCallbacks(tick)", STATS)
        self.assertIn("listener.sample(s.rtt, s.jitter, s.frameLoss, s.kbps, s.packetLoss)", STATS)
        self.assertIn("parent.indexOfChild(performance)", STATS)
        self.assertIn("notification.getBottom()", STATS)
        self.assertIn("badge.setClickable(false)", STATS)
        self.assertIn('text + "\\n" + notice', STATS)

    def test_java_samples_and_legacy_jni(self):
        java = shutil.which("java") or ROOT.parent / "串流项目/build/android-tools/jdk-17.0.21.1+2/bin/java.exe"
        if not Path(java).is_file():
            self.skipTest("JDK 17 required")
        # Run the production counters and tick logic. An unlinked JNI method reproduces the
        # legacy core, and a fake main handler verifies that a stop inside the callback sticks.
        code = CHECK.replace("/*COUNTERS*/", section("interface Listener", "private final Window window"))
        code = code.replace("/*TICK*/", section("private long packets()", "void setHidden("))
        with TemporaryDirectory() as tmp:
            file = Path(tmp) / "Check.java"
            file.write_text(code, encoding="utf-8")
            subprocess.run([str(java), "-Dfile.encoding=UTF-8", "--source", "17", str(file)],
                           check=True, timeout=25)


CHECK = """
import java.util.Locale;
class Check {
    /*COUNTERS*/
    /*TICK*/
    final Window window = new Window();
    boolean packetsSupported = true, running, detailed, displayStats = true;
    String stats = "";
    final Runnable tick = this::measure;
    final Handler main = new Handler();
    int calls;
    Listener listener = (rtt, jitter, frames, rate, packets) -> {
        expect(rtt == 33 && jitter == 7 && frames == 0 && rate == 4000 && packets == -1);
        expect(stats.contains("丢帧") && !stats.contains("丢包") && stats.contains("4.0 Mbps"));
        calls++;
        stop();
    };
    static class Handler {
        Runnable pending;
        void postDelayed(Runnable r, long delay) { expect(delay == 1000 && pending == null); pending = r; }
        void removeCallbacks(Runnable r) { pending = null; }
    }
    static class SystemClock { static long now; static long elapsedRealtime() { return now; } }
    static class MoonBridge { static long getEstimatedRttInfo() { return pair(33,7); } }
    void render() {}
    static void expect(boolean ok) { if (!ok) throw new AssertionError(); }
    static long pair(int high, int low) { return ((long)high << 32) | (low & 0xffffffffL); }
    public static void main(String[] args) {
        Window w = new Window();
        w.start(100, pair(500,10));
        w.video(10,100,false); // SPS and PPS count toward bitrate only
        w.video(10,200,false);
        w.video(10,124700,true);
        w.video(12,125000,true);
        Sample a = w.finish(1100, pair(42,9), pair(700,13));
        expect(a.rtt == 42 && a.jitter == 9 && a.kbps == 2000);
        expect(a.frameLoss == 333 && a.packetLoss == 15);
        Sample b = w.finish(2100,-1,pair(700,13));
        expect(b.kbps == 0 && b.rtt == -1 && b.jitter == -1 && b.packetLoss == -1 && b.frameLoss == -1);
        w.video(15,100000,true);
        w.video(15,100000,true);
        w.video(14,50000,true);
        Sample c = w.finish(4100, pair(30,0), -1);
        expect(c.frameLoss == 667 && c.kbps == 1000 && c.packetLoss == -1);
        expect(w.finish(5100, 0, pair(900,14)).packetLoss == -1);
        expect(w.finish(6100, 0, pair(1100,14)).packetLoss == 0);
        expect(w.finish(7100, 0, pair(9,1)).packetLoss == -1);
        w.start(0, pair(-2,-2));
        w.video(Integer.MAX_VALUE,100,true);
        w.video(Integer.MIN_VALUE,100,true);
        Sample d = w.finish(1000, pair(15,1), pair(2,0));
        expect(d.frameLoss == 0 && d.packetLoss == 500);
        expect(w.finish(1000, -1, pair(3,2)).kbps == -1);
        Check session = new Check();
        session.start();
        session.start();
        expect(!session.packetsSupported);
        session.window.video(1,500000,true);
        SystemClock.now = 1000;
        session.main.pending.run();
        expect(session.calls == 1 && session.main.pending == null);
        Check hidden = new Check();
        hidden.displayStats = false;
        hidden.listener = (rtt, jitter, frames, rate, packets) -> {
            expect(rtt == 33 && frames == 0 && rate == 1000 && packets == -1);
            hidden.calls++;
        };
        hidden.start();
        hidden.window.video(1,125000,true);
        SystemClock.now = 2000;
        hidden.main.pending = null;
        hidden.tick.run();
        expect(hidden.calls == 1 && hidden.stats.isEmpty() && hidden.main.pending != null);
        hidden.stop();
    }
}
"""


if __name__ == "__main__":
    unittest.main()
