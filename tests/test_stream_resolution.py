"""Exercise the session selector and actual injected Java with fake decoder capabilities."""

from pathlib import Path
import runpy
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "android/src/com/limelight"


class ResolutionTests(unittest.TestCase):
    def test_both_modes_resume_only(self):
        home = (SRC / "HomeStream.java").read_text(encoding="utf-8")
        launcher = (ROOT / "android/src/cn/home/streamgateway/MainActivity.java").read_text(encoding="utf-8")
        prepare = home.split("private Intent prepare()", 1)[1].split("private String readInfo()", 1)[0]
        retry = prepare.split("if (resumeOnly) {", 1)[1].split("}", 1)[0]
        self.assertIn("return authenticatedGame(cert, uuid, false);", retry)
        self.assertIn("cert == null || uuid.isEmpty()", retry)
        self.assertLess(prepare.index(retry), prepare.index("pairOnce("))
        self.assertIn("resumeOnly && host.runningGameId == 0", home)
        self.assertIn('putExtra("homeResumeOnly", action == Action.RETRY)', launcher)
        self.assertIn('putExtra("homeSupports4K", http.supports4K(serverInfo))', home)
        self.assertNotIn('putInt("homeResolution"', launcher)

    def test_selector_and_bitrate(self):
        java = shutil.which("java") or ROOT.parent / "串流项目/build/android-tools/jdk-17.0.21.1+2/bin/java.exe"
        if not Path(java).is_file():
            self.skipTest("JDK 17 required")
        replacements = {}

        def collect(_, changes):
            replacements.update(changes)

        runpy.run_path(str(ROOT / "android/patch_resolution.py"))["apply"](None, collect)
        config = next(code for key, code in replacements.items() if key.startswith("final boolean remoteStream"))
        decoder = replacements["public int getActiveVideoFormat() {"].split("public int getActiveVideoFormat()")[0]
        self.assertIn('.putExtra("homeResolution", homeResolution)', replacements['.putExtra("remoteCap", nextKbps)'])
        with ZipFile(ROOT / "source/moonlight-android-12.2-full.zip") as bundle:
            prefs = bundle.read("moonlight-android-12.2/app/src/main/java/com/limelight/"
                                "preferences/PreferenceConfiguration.java").decode("utf-8")
        rate = prefs[prefs.index("private static int getWidthFromResolutionString"):
                     prefs.index("private static String getResolutionString")]
        rate += prefs[prefs.index("public static int getDefaultBitrate(String"):
                      prefs.index("public static boolean getDefaultSmallMode")]
        code = HARNESS.replace("/*RATE*/", rate).replace("/*DECODER*/", decoder).replace(
            "/*GAME*/", replacements["private boolean homeForeground;"]).replace("/*CONFIG*/", config)
        for name in ("StreamResolution", "RemoteRecovery", "RemoteQuality"):
            source = (SRC / (name + ".java")).read_text(encoding="utf-8")
            code += source[source.index("public final class"):].replace("public final class", "final class")
        with TemporaryDirectory() as tmp:
            script = Path(tmp) / "Check.java"
            script.write_text(code, encoding="utf-8")
            subprocess.run([str(java), "-Dfile.encoding=UTF-8", "--source", "17", str(script)],
                           check=True, timeout=20)


HARNESS = """
class Check {
    /*GAME*/
    static class PreferenceConfiguration {
        int width = 1920, height = 1080, fps = 60, bitrate = 15000;
        /*RATE*/
    }
    static class MoonBridge {
        static final int VIDEO_FORMAT_MASK_H264 = 1, VIDEO_FORMAT_MASK_H265 = 2, VIDEO_FORMAT_MASK_AV1 = 4;
    }
    static class MediaCodecInfo {
        boolean hardware = true;
        int maxWidth = 3840;
        boolean isHardwareAccelerated() { return hardware; }
        MediaCodecInfo getCapabilitiesForType(String mime) { return this; }
        VideoCapabilities getVideoCapabilities() { return new VideoCapabilities(); }
        class VideoCapabilities {
            boolean areSizeAndRateSupported(int w, int h, int rate) { return w <= maxWidth && rate <= 60; }
        }
    }
    static class Decoder {
        int initialWidth = 1920, initialHeight = 1080, videoFormat = 1, refreshRate = 60;
        boolean performance = true;
        MediaCodecInfo avcDecoder = new MediaCodecInfo(), hevcDecoder = avcDecoder, av1Decoder = avcDecoder;
        boolean decoderCanMeetPerformancePoint(MediaCodecInfo.VideoCapabilities c, PreferenceConfiguration p) {
            return performance;
        }
        /*DECODER*/
    }
    static class HomeStream { static boolean isRemoteAddress(String address) { return address.equals("remote"); } }
    final String EXTRA_HOST = "Host";
    final Decoder decoderRenderer = new Decoder();
    PreferenceConfiguration prefConfig;
    boolean remote, saver, host4k = true, connected = true, displayedFailureDialog;
    int request, changes;
    Check getIntent() { return this; }
    String getStringExtra(String key) { return remote ? "remote" : "local"; }
    int getIntExtra(String key, int fallback) { return key.equals("homeResolution") ? request : fallback; }
    boolean getBooleanExtra(String key, boolean fallback) {
        return key.equals("homeSupports4K") ? host4k : key.equals("remoteDataSaver") ? saver : fallback;
    }
    boolean isFinishing() { return false; }
    boolean isDestroyed() { return false; }
    boolean isInPictureInPictureMode() { return false; }
    void returnToHost(int reason, int cap) { check(reason == StreamResolution.CHANGE); changes++; }
    void configure(int height) {
        request = height;
        homeResolution = 0;
        homeForeground = true;
        prefConfig = new PreferenceConfiguration();
        /*CONFIG*/
    }
    static void check(boolean ok) { if (!ok) throw new AssertionError(); }
    public static void main(String[] args) {
        Check g = new Check();
        for (int h : new int[]{540, 720, 1080, 1440, 2160}) {
            g.configure(h);
            check(g.currentStreamResolution() == h && g.prefConfig.width == h * 16 / 9 && g.prefConfig.height == h);
            check(g.prefConfig.bitrate == (h == 540 ? 5000 : h == 720 ? 10000 : 15000));
        }
        g.configure(0);
        check(g.prefConfig.height == 1080 && g.prefConfig.bitrate == 15000);
        check(StreamResolution.limitBitrate(1200, 8000) == 1200);
        check(StreamResolution.limitBitrate(0, 0) > 0);
        g.remote = g.saver = true;
        g.configure(2160);
        check(g.currentStreamResolution() == 0);
        for (int h : new int[]{1080, 1440, 2160, -1, 0x7fffffff}) {
            check(!g.supportsStreamResolution(h));
            g.changeStreamResolution(h);
        }
        check(g.changes == 0);
        g.changeStreamResolution(720);
        g.changeStreamResolution(720);
        check(g.changes == 1);
        g.remote = false;
        g.configure(0);
        g.host4k = false;
        check(!g.supportsStreamResolution(2160) && g.supportsStreamResolution(1440));
        g.host4k = true;
        g.decoderRenderer.avcDecoder.maxWidth = 2560;
        check(!g.supportsStreamResolution(2160));
        g.decoderRenderer.performance = false;
        check(!g.supportsStreamResolution(1440) && g.supportsStreamResolution(720));
        g.decoderRenderer.avcDecoder.hardware = false;
        check(!g.supportsStreamResolution(720) && g.supportsStreamResolution(0));
        g.homeForeground = false;
        g.changeStreamResolution(1080);
        check(g.changes == 1);
        RemoteRecovery r = new RemoteRecovery();
        check(r.retry(1000, 12000, 3500, true) == 1800);
        long changeAt = r.allowChangeAt();
        check(r.expired(60000) && r.beginResolutionChange(60000) == 1800);
        check(!r.expired(60000) && r.cap() == 3500 && r.allowChangeAt() == changeAt);
        for (int h : new int[]{0, 540, 720, 1440, 2160}) {
            g.configure(h);
            check(new RemoteQuality(g.prefConfig.bitrate, r.cap(), true).bitrate() == 3500);
        }
    }
}
"""


if __name__ == "__main__":
    unittest.main()
