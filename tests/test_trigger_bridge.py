"""Test the pinned 0x5503 path, including JNI delivery to a JVM with no Android device."""

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "android"))
import native_stats
import patch_triggers


class TriggerBridgeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.java = self.work / "com/limelight"
        self.core = self.work / "core"
        with ZipFile(native_stats.SOURCE) as bundle:
            for name in ("callbacks.c", "moonlight-common-c/src/ControlStream.c",
                         "moonlight-common-c/src/Limelight.h"):
                path = self.core / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(bundle.read(native_stats.PREFIX + name))
            for name in ("nvstream/jni/MoonBridge.java", "Game.java", "nvstream/NvConnectionListener.java",
                         "nvstream/av/audio/AudioRenderer.java", "nvstream/av/video/VideoDecoderRenderer.java"):
                path = self.java / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(bundle.read("moonlight-android-12.2/app/src/main/java/com/limelight/" + name))
        patch_triggers.apply_native(self.core)
        patch_triggers.apply(self.java, lambda file, changes: patch_triggers._replace_once(self.java / file, changes))
        self.callbacks = (self.core / "callbacks.c").read_text(encoding="utf-8")

    def test_control_packet_reaches_async_callback_only_when_complete(self):
        stream = (self.core / "moonlight-common-c/src/ControlStream.c").read_text(encoding="utf-8")
        self.assertIn("0x5503, // Set Adaptive Triggers", stream)
        self.assertIn("packetTypes == packetTypesGen7Enc", stream)
        self.assertNotIn("packetTypes[IDX_DS_ADAPTIVE_TRIGGERS]", stream)
        guard = "packetLength < (int)sizeof(*ctlHdr) + 5 + 2 * DS_EFFECT_PAYLOAD_SIZE"
        self.assertLess(stream.index(guard), stream.index("queuedCb = malloc("))
        self.assertIn("ListenerCallbacks.setAdaptiveTriggers(", stream)
        self.assertIn("PltJoinThread(&asyncCallbackThread)", stream)
        self.assertIn(".setAdaptiveTriggers = BridgeClSetAdaptiveTriggers,", self.callbacks)
        self.assertIn(".rumbleTriggers = BridgeClRumbleTriggers,", self.callbacks)

    @unittest.skipUnless(sys.platform == "win32" and sys.maxsize > 2**32, "Windows x64 host test")
    def test_real_jni_callback(self):
        # Reuse the project's cached Clang and JDK to run the callback under -Xcheck:jni.
        # No Android build, installation, stream, or Bluetooth hardware is needed.
        cache = ROOT / "runtime/android-native" / ("ndk-r28c-" + native_stats.NDK_SHA[:12])
        tools = ROOT.parent / "串流项目/build/android-tools"
        javac = shutil.which("javac")
        home = os.environ.get("JAVA_HOME")
        jdk = (Path(home) if home else Path(javac).resolve().parents[1] if javac
               else next(tools.glob("jdk-17*"), None))
        if not jdk or not (jdk / "include/jni.h").is_file() or not (cache / "bin/clang.exe").is_file():
            self.skipTest("requires offline JDK and Android NDK Clang")
        self.write_test_java()
        self.write_test_native()
        run = lambda args: subprocess.run(args, check=True, cwd=self.work, timeout=30)
        run([jdk / "bin/javac.exe", "-encoding", "UTF-8", "-proc:none", "-d", self.work,
             *self.java.rglob("*.java")])
        run([cache / "bin/clang.exe", "--target=x86_64-pc-windows-msvc", "-ffreestanding",
             "-I.", "-I", jdk / "include", "-I", jdk / "include/win32", "-O2",
             "-c", "bridge.c", "-o", "bridge.obj"])
        run([cache / "bin/ld.lld.exe", "-flavor", "link", "/dll", "/noentry", "/nodefaultlib",
             "/out:moonlight-core.dll", "bridge.obj"])
        run([jdk / "bin/java.exe", "-ea", "-Xcheck:jni", "-Djava.library.path=.", "-cp", ".", "com.limelight.Game"])

    def write_test_java(self):
        path = self.java / "nvstream/NvConnectionListener.java"
        source = re.sub(r"    (void .+);", r"    default \1 {}", path.read_text(encoding="utf-8"))
        path.write_text(source, encoding="utf-8")
        patch_triggers._replace_once(self.java / "nvstream/jni/MoonBridge.java", [
            ("public static native void init();", """public static native void init();
    public static native void emit(int controller, int flags, int count);"""),
        ])
        # Use the real patched Game callback with a recording receiver.
        path = self.java / "Game.java"
        method = re.search(r"    public void homeAdaptiveTriggers\(.*?\n    }", path.read_text(encoding="utf-8"), re.S)[0]
        path.write_text("""
package com.limelight;
import com.limelight.nvstream.NvConnectionListener;
import com.limelight.nvstream.jni.MoonBridge;
public class Game implements NvConnectionListener {
    private final Game homeTriggers = this;
    private int calls, slot, event, leftType, rightType;
    private byte[] left, right;
    private boolean fail;
""" + method + """
    void accept(int c, int f, int l, int r, byte[] a, byte[] b) {
        if (fail) { fail = false; throw new IllegalStateException("simulated optional callback failure"); }
        calls++; slot = c; event = f; leftType = l; rightType = r; left = a; right = b;
    }
    public static void main(String[] args) {
        MoonBridge.emit(0, 12, 1); // not connected yet
        MoonBridge.setupBridge(null, null, new NvConnectionListener() {});
        MoonBridge.emit(0, 12, 1);
        Game first = new Game();
        MoonBridge.setupBridge(null, null, first);
        MoonBridge.emit(16, 12, 1);
        MoonBridge.emit(0, 0x80, 1);
        MoonBridge.bridgeClSetAdaptiveTriggers(0, 12, 33, 37, new byte[9], new byte[10]);
        MoonBridge.bridgeClSetAdaptiveTriggers(0, 12, 33, 37, new byte[10], null);
        assert first.calls == 0;
        MoonBridge.emit(15, 0x8c, 1);
        assert first.calls == 1 && first.slot == 15 && first.event == 12;
        assert first.leftType == 0x21 && first.rightType == 0x25;
        assert first.left.length == 10 && first.right.length == 10;
        assert first.left[0] == (byte)0xf8 && first.left[9] == 1;
        assert first.right[0] == 0x44 && first.right[9] == 2;
        byte[] previous = first.left;
        first.fail = true;
        MoonBridge.emit(0, 8, 2049);
        assert first.calls == 2049 && first.event == 8 && previous != first.left;
        MoonBridge.cleanupBridge();
        MoonBridge.emit(1, 4, 1);
        Game next = new Game();
        MoonBridge.setupBridge(null, null, next);
        MoonBridge.emit(1, 4, 1);
        assert first.calls == 2049 && next.calls == 1 && next.event == 4;
    }
}
""", encoding="utf-8")

    def write_test_native(self):
        # Only the Android thread attachment and source of the parsed packet are simulated.
        lookup = next(line for line in self.callbacks.splitlines() if "BridgeClSetAdaptiveTriggersMethod =" in line)
        callback = re.search(r"static void BridgeClSetAdaptiveTriggers\(.*?\n}", self.callbacks, re.S)[0]
        header = (self.core / "moonlight-common-c/src/Limelight.h").read_text(encoding="utf-8")
        defines = "\n".join(line for line in header.splitlines() if line.startswith("#define DS_EFFECT_"))
        (self.work / "stdio.h").write_text("#include <stddef.h>\n", encoding="ascii")
        (self.work / "bridge.c").write_text("""
#include <jni.h>
#include <stdint.h>
static jclass GlobalBridgeClass;
static jmethodID BridgeClSetAdaptiveTriggersMethod;
static JNIEnv* current;
static JNIEnv* GetThreadEnv(void) { return current; }
""" + defines + "\n" + callback + """
JNIEXPORT void JNICALL Java_com_limelight_nvstream_jni_MoonBridge_init(JNIEnv *env, jclass clazz) {
""" + lookup + """
}
JNIEXPORT void JNICALL Java_com_limelight_nvstream_jni_MoonBridge_emit(
        JNIEnv *env, jclass clazz, jint controller, jint flags, jint count) {
    static uint8_t left[10] = {0xf8, 0x03, 0, 0xda, 0xb6, 0x2d, 0, 0, 0, 1};
    static uint8_t right[10] = {0x44, 0, 7, 0, 0, 0, 0, 0, 0, 2};
    current = env;
    GlobalBridgeClass = clazz;
    while (count-- > 0) BridgeClSetAdaptiveTriggers(controller, flags, 0x21, 0x25, left, right);
}
""", encoding="ascii")
