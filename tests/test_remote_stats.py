"""Offline LAN and remote statistics tests against the real sampler and decoder patch."""

import os
from pathlib import Path
import runpy
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "android/src/com/limelight/RemoteStats.java"
PATCH = ROOT / "android/patch_stats.py"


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

            def modify(file, changes, expected_count=1):
                path = java / file
                text = path.read_text(encoding="utf-8")
                for before, after in changes:
                    self.assertEqual(text.count(before), expected_count, before)
                    text = text.replace(before, after)
                path.write_text(text, encoding="utf-8")

            runpy.run_path(str(PATCH))["apply"](java, modify)
            game = (java / "Game.java").read_text(encoding="utf-8")
            decoder = (java / renderer).read_text(encoding="utf-8")
        self.assertEqual(decoder.count("meter.recordVideo("), 1)
        self.assertIn("frameNumber, decodeUnitLength, decodeUnitType == MoonBridge.BUFFER_TYPE_PICDATA", decoder)
        self.assertEqual(decoder.count("meter.recordRendered()"), 1)
        self.assertEqual(decoder.count("recordRenderedFrame();"), 2)
        self.assertEqual(decoder.count("totalFramesRendered++;"), 1)
        self.assertIn("volatile com.limelight.RemoteStats", decoder)
        self.assertIn("new RemoteStats(", game)
        self.assertIn("quality != null ? this::onRemoteSample : null", game)
        self.assertIn("controls::setPerformance", game)
        self.assertIn("decoderRenderer.setRemoteStats(remoteStats)", game)
        self.assertIn("decoderRenderer.setRemoteStats(null)", game)
        self.assertLess(game.index("remoteStats.start();"), game.index("decoderRenderer.setRemoteStats(remoteStats)"))
        self.assertNotIn("remoteStats.setPerformanceReport(", game)
        self.assertLess(game.index("stopRemoteStats();", game.index("private void stopConnection()")),
                        game.index("conn.stop();", game.index("private void stopConnection()")))

    def test_java_samples_and_legacy_jni(self):
        # Compile the complete production class. Its native packetStats symbol
        # is intentionally unlinked, as it would be with an older streaming core.
        path = os.environ.get("PATH", "")
        if os.environ.get("JAVA_HOME"):
            path = str(Path(os.environ["JAVA_HOME"]) / "bin") + os.pathsep + path
        for jdk in (ROOT.parent / "串流项目/build/android-tools").glob("jdk-17*"):
            path += os.pathsep + str(jdk / "bin")
        javac, java = (shutil.which(tool, path=path) for tool in ("javac", "java"))
        if not javac or not java:
            self.skipTest("JDK 17 required")
        with TemporaryDirectory() as tmp:
            files = [SOURCE]
            for name, code in {**STUBS, "com.limelight.Check": CHECK}.items():
                package, cls = name.rsplit(".", 1)
                file = Path(tmp) / (cls + ".java")
                file.write_text(f"package {package};\n{code}", encoding="utf-8")
                files.append(file)
            subprocess.run([javac, "--release", "17", "-encoding", "UTF-8", "-proc:none",
                            "-d", tmp, *files], check=True, timeout=30)
            subprocess.run([java, "-ea", "-cp", tmp, "com.limelight.Check"], check=True, timeout=15)


STUBS = {
    "android.os.Looper": """public class Looper {
        static final Looper MAIN = new Looper();
        public static Looper getMainLooper() { return MAIN; }
    }""",
    "android.os.SystemClock": """public class SystemClock {
        public static long now;
        public static long elapsedRealtime() { return now; }
    }""",
    "android.os.Handler": """public class Handler {
        public static Runnable pending;
        public Handler(Looper looper) { assert looper == Looper.MAIN; }
        public boolean postDelayed(Runnable r, long delay) {
            assert delay == 1000 && pending == null : "duplicate or mistimed sample";
            pending = r;
            return true;
        }
        public void removeCallbacks(Runnable r) { if (pending == r) pending = null; }
        public static void tick(int elapsed) {
            Runnable current = pending;
            pending = null;
            SystemClock.now += elapsed;
            current.run();
        }
    }""",
    "com.limelight.nvstream.jni.MoonBridge": """public class MoonBridge {
        public static long timing;
        public static long getEstimatedRttInfo() { return timing; }
    }""",
}


CHECK = """
import android.os.Handler;
import com.limelight.RemoteStats.Sample;
import com.limelight.RemoteStats.Window;
import com.limelight.nvstream.jni.MoonBridge;
import java.util.ArrayList;
class Check {
    static void expect(boolean ok) { if (!ok) throw new AssertionError(); }
    static long pair(int high, int low) { return ((long)high << 32) | (low & 0xffffffffL); }
    static void samples() {
        Window w = new Window();
        w.start(100, pair(500,10));
        w.video(10,100,false); // SPS and PPS count toward bitrate only
        w.video(10,200,false);
        w.video(10,124700,true);
        w.video(12,125000,true);
        for (int i = 0; i < 60; i++) w.rendered();
        Sample a = w.finish(1100, pair(42,9), pair(700,13));
        assert a.fps == 60 && a.line().equals("60 FPS  ·  42 ms") : a.line();
        expect(a.rtt == 42 && a.jitter == 9 && a.kbps == 2000);
        expect(a.frameLoss == 333 && a.packetLoss == 15);
        Sample b = w.finish(2100,-1,pair(700,13));
        assert b.fps == 0 && b.line().equals("0 FPS  ·  — ms") : b.line();
        expect(b.kbps == 0 && b.rtt == -1 && b.jitter == -1 && b.packetLoss == -1 && b.frameLoss == -1);
        w.video(15,100000,true);
        w.video(15,100000,true);
        w.video(14,50000,true);
        for (int i = 0; i < 117; i++) w.rendered();
        Sample c = w.finish(4100, pair(30,0), -1);
        assert c.fps == 59 : "58.5 FPS over a delayed tick rounds up";
        expect(c.frameLoss == 667 && c.kbps == 1000 && c.packetLoss == -1);
        expect(w.finish(5100, 0, pair(900,14)).packetLoss == -1);
        expect(w.finish(6100, 0, pair(1100,14)).packetLoss == 0);
        expect(w.finish(7100, 0, pair(9,1)).packetLoss == -1);
        w.start(0, pair(-2,-2));
        w.video(Integer.MAX_VALUE,100,true);
        w.video(Integer.MIN_VALUE,100,true);
        Sample d = w.finish(1000, pair(15,1), pair(2,0));
        expect(d.frameLoss == 0 && d.packetLoss == 500);
        w.rendered();
        Sample invalid = w.finish(1000, -1, pair(3,2));
        assert invalid.kbps == -1 && invalid.fps == -1 && invalid.line().equals("— FPS  ·  — ms");
        assert w.finish(2000, pair(42, 9), -1).fps == 0;
    }

    static final ArrayList<String> lines = new ArrayList<>();
    static String last() { return lines.get(lines.size()-1); }

    static void lan() throws InterruptedException {
        RemoteStats local = new RemoteStats(true, null, lines::add);
        MoonBridge.timing = pair(25, 7);
        local.start();
        local.start();
        assert lines.size() == 1 && "— FPS  ·  — ms".equals(last());
        Thread[] workers = new Thread[3];
        for (int i = 0; i < workers.length; i++) {
            workers[i] = new Thread(() -> { for (int f = 0; f < 25; f++) local.recordRendered(); });
            workers[i].start();
        }
        for (Thread t : workers) t.join();
        Handler.tick(1250);
        assert "60 FPS  ·  25 ms".equals(last()) : last();
        for (int mode : new int[]{0, 1, 2}) {
            local.setMode(mode);
            if (mode == 0) assert last() == null;
            for (int i = 0; i < 30; i++) local.recordRendered();
            Handler.tick(1000);
            if (mode == 0) assert last() == null;
            else assert "30 FPS  ·  25 ms".equals(last()) : last();
        }
        Runnable late = Handler.pending;
        local.stop();
        assert last() == null && Handler.pending == null;
        late.run();
        assert last() == null && Handler.pending == null;
    }

    static void remote() {
        MoonBridge.timing = pair(33, 7);
        int[] calls = {0};
        RemoteStats[] session = new RemoteStats[1];
        session[0] = new RemoteStats(true, (rtt, jitter, frames, rate, packets) -> {
            assert rtt == 33 && jitter == 7 && frames == 0 && rate == 4000 && packets == -1;
            calls[0]++;
            session[0].stop(); // do not reschedule after a stop inside the callback
        }, lines::add);
        session[0].start();
        session[0].recordVideo(1, 500000, true);
        Handler.tick(1000);
        assert calls[0] == 1 && Handler.pending == null && last() == null;
        RemoteStats hidden = new RemoteStats(false, (rtt, jitter, frames, rate, packets) -> {
            assert rtt == 33 && frames == 0 && rate == 1000 && packets == -1;
            calls[0]++;
        }, lines::add);
        hidden.start();
        hidden.recordVideo(1, 125000, true);
        Handler.tick(1000);
        assert calls[0] == 2 && last() == null && Handler.pending != null;
        hidden.setMode(1);
        assert "0 FPS  ·  33 ms".equals(last());
        hidden.setMode(0);
        hidden.recordVideo(2, 125000, true);
        Handler.tick(1000);
        assert calls[0] == 3 && last() == null;
        hidden.stop();
        assert Handler.pending == null;
    }

    public static void main(String[] args) throws Exception {
        samples();
        lan();
        remote();
    }
}
"""


if __name__ == "__main__":
    unittest.main()
