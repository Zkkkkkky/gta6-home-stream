"""Exercise the real DualSense battery state and game session without Android hardware."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "android/src"
STUBS = {
    "android.Manifest": """public class Manifest {
        public static class permission { public static final String BLUETOOTH_CONNECT = "connect"; }
    }""",
    "android.os.Build": "public class Build { public static class VERSION { public static int SDK_INT = 35; }}",
    "android.content.pm.PackageManager": "public class PackageManager { public static final int PERMISSION_GRANTED = 0; }",
    "android.content.Context": """public class Context {
        public static final int MODE_PRIVATE = 0;
        public int permission = -1;
        public boolean enabled = true;
        public Context getApplicationContext() { return this; }
        public int checkSelfPermission(String name) { return permission; }
        public Context getSharedPreferences(String name, int mode) { return this; }
        public boolean getBoolean(String key, boolean fallback) { return enabled; }
        public Context edit() { return this; }
        public Context putBoolean(String key, boolean value) { enabled = value; return this; }
        public void apply() {}
    }""",
    "cn.home.streamgateway.DualSenseBluetooth": """class DualSenseBluetooth {
        DualSenseBluetooth(android.content.Context c, int id) {
            throw new AssertionError("Battery display must not open a Bluetooth trigger route");
        }
    }""",
    "cn.home.streamgateway.TriggerStream": """class TriggerStream {
        TriggerStream(int slot, DualSenseBluetooth device, java.util.concurrent.ScheduledExecutorService out) {}
        void stop() {}
        String status() { return ""; }
        void accept(int slot, int flags, int lt, int rt, byte[] left, byte[] right) {}
    }""",
}

PROBE = r"""
package cn.home.streamgateway;
import android.content.Context;
import com.limelight.PadBattery;
import java.util.ArrayList;

public class BatteryProbe {
    static void levels() {
        for (float invalid : new float[]{Float.NaN, -0.01f, 1.01f, Float.NEGATIVE_INFINITY, Float.POSITIVE_INFINITY}) {
            PadBattery absent = PadBattery.from(invalid, false);
            assert absent.percent == -1 && !absent.low() : "invalid reading shown as empty";
            assert absent.percentage.isEmpty() : "unknown readings must not show a number";
        }
        for (int i = 0; i <= 100; i++) {
            PadBattery pad = PadBattery.from(i / 100f, false);
            assert pad.percent == i && !pad.charging && pad.low() == (i <= 20) : i;
            PadBattery charging = PadBattery.from(i / 100f, true);
            assert charging.percent == i && charging.charging && !charging.low() : i;
            assert pad.percentage.equals(i + "%") && charging.percentage.equals(pad.percentage) : i;
        }
        assert PadBattery.from(.125f, false).percent == 13;
        assert PadBattery.from(.999f, false).percent == 100;
    }

    static void session(boolean granted) {
        Context app = new Context();
        app.permission = granted ? 0 : -1;
        app.enabled = !granted; // test both denied permission and a disabled trigger preference
        StreamTriggers stream = new StreamTriggers();
        stream.configure(app);
        stream.visible(true);
        ArrayList<PadBattery> events = new ArrayList<>();
        stream.onBattery(events::add);
        assert events.size() == 1 && events.get(0) == null;
        PadBattery first = PadBattery.from(.84f, false);
        stream.bind(1, 25);
        stream.reportBattery(25, 1, first);
        assert events.get(events.size()-1).percent == 84;

        ArrayList<PadBattery> panel = new ArrayList<>();
        stream.onBattery(panel::add);
        assert panel.size() == 1 && panel.get(0).percent == 84 : "panel should show cached level immediately";
        int previous = events.size();
        stream.bind(1, 25);
        stream.reportBattery(25, 1, PadBattery.from(.84f, false));
        assert panel.size() == 1 : "duplicate sample should not redraw";
        stream.reportBattery(25, 1, PadBattery.from(.84f, true));
        assert panel.size() == 2 && panel.get(1).charging : "charging changed at fixed capacity";
        stream.bind(1, 26);
        PadBattery pending = panel.get(panel.size()-1);
        assert pending != null && pending.percent == -1 : "old percentage on new controller";
        int count = panel.size();
        stream.reportBattery(25, 1, first);
        stream.reportBattery(26, 0, first);
        stream.removed(25);
        assert panel.size() == count : "stale device or wrong slot";
        stream.reportBattery(26, 1, PadBattery.from(.16f, true));
        assert panel.get(panel.size()-1).charging && panel.get(panel.size()-1).percent == 16;
        assert events.size() == previous : "old listener still active";

        stream.bind(2, 26);
        count = panel.size();
        stream.reportBattery(26, 1, first);
        assert panel.size() == count : "old slot surviving reassignment";
        stream.reportBattery(26, 2, PadBattery.from(0f, false));
        assert panel.get(panel.size()-1).low() : "valid empty battery was hidden";
        stream.removed(26);
        assert panel.get(panel.size()-1) == null : "icon still visible after removal";
        count = panel.size();
        stream.reportBattery(26, 2, first);
        assert panel.size() == count;

        stream.bind(0, 27);
        stream.onBattery(null);
        count = panel.size();
        stream.reportBattery(27, 0, first);
        assert panel.size() == count : "detached panel updated";
        stream.onBattery(panel::add);
        assert panel.get(panel.size()-1).percent == 84;
        stream.end();
        count = panel.size();
        stream.reportBattery(27, 0, first);
        stream.bind(0, 28);
        stream.reportBattery(28, 0, first);
        assert panel.size() == count : "late callbacks after stream ended";
    }

    public static void main(String[] args) {
        levels();
        session(false);
        session(true);
    }
}
"""


class PadBatteryTests(unittest.TestCase):
    def test_readings_and_session(self):
        path = os.environ.get("PATH", "")
        if os.environ.get("JAVA_HOME"):
            path = str(Path(os.environ["JAVA_HOME"]) / "bin") + os.pathsep + path
        for jdk in (ROOT.parent / "串流项目/build/android-tools").glob("jdk-17*"):
            path += os.pathsep + str(jdk / "bin")
        javac, java = (shutil.which(tool, path=path) for tool in ("javac", "java"))
        if not javac or not java:
            self.skipTest("JDK 17 required")
        with TemporaryDirectory() as tmp:
            sources = [SRC / "com/limelight/PadBattery.java", SRC / "cn/home/streamgateway/StreamTriggers.java"]
            for name, stub in STUBS.items():
                package, cls = name.rsplit(".", 1)
                source = Path(tmp, cls + ".java")
                source.write_text(f"package {package};\n{stub}", encoding="utf-8")
                sources.append(source)
            probe = Path(tmp, "BatteryProbe.java")
            probe.write_text(PROBE, encoding="utf-8")
            subprocess.run([javac, "--release", "17", "-proc:none", "-encoding", "UTF-8",
                            "-d", tmp, *sources, probe], check=True, timeout=30)
            subprocess.run([java, "-ea", "-cp", tmp, "cn.home.streamgateway.BatteryProbe"],
                           check=True, timeout=15)
