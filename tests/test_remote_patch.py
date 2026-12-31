"""Offline regression tests for the Android overlay. No device, network or signing material."""

from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
ANDROID = ROOT / "android"
JAVA = ANDROID / "src/com/limelight"
SOURCE = ROOT / "source/moonlight-android-12.2-full.zip"
PREFIX = "moonlight-android-12.2/app/src/main/java/com/limelight/"
FILES = ("Game.java", "nvstream/NvConnection.java", "nvstream/http/NvHTTP.java",
         "nvstream/http/PairingManager.java", "utils/Dialog.java", "preferences/StreamSettings.java",
         "nvstream/jni/MoonBridge.java", "binding/input/ControllerHandler.java",
         "binding/video/MediaCodecDecoderRenderer.java")


class RemotePatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        runtime = ROOT / "runtime"
        runtime.mkdir(exist_ok=True)
        tmp = TemporaryDirectory(dir=runtime)
        cls.addClassCleanup(tmp.cleanup)
        cls.stage = Path(tmp.name)
        target = cls.stage / "com/limelight"
        with ZipFile(SOURCE) as source:
            for name in FILES:
                path = target / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(source.read(PREFIX + name))
        subprocess.run([sys.executable, "-B", str(ANDROID / "patch_moonlight.py"), str(cls.stage)], check=True)
        cls.game, cls.conn, cls.http, cls.pair, *_ = [
            (target / name).read_text(encoding="utf-8") for name in FILES]
        cls.home = (JAVA / "HomeStream.java").read_text(encoding="utf-8")

    def test_pairing_stays_on_home_lan(self):
        prepare = self.home.split("private Intent prepare()", 1)[1].split("private String readInfo()", 1)[0]
        remote = prepare.split("if (remote) {", 1)[1].split("}", 1)[0]
        self.assertIn("cert == null || uuid.isEmpty()", remote)
        self.assertIn("return authenticatedGame(cert, uuid, false);", remote)
        self.assertNotIn("catch", remote)
        self.assertLess(prepare.index(remote), prepare.index("pairOnce("))
        self.assertNotIn("http.unpair();", self.pair)

    def test_only_pinned_control_requests(self):
        check = self.http.split("public void checkServerTrusted", 1)[1].split("defaultTrustManager.", 1)[0]
        self.assertIn("if (isRemoteHost())", check)
        self.assertIn("!serverCert.equals(certs[0])", check)
        self.assertIn("throw new CertificateException", check)
        self.assertIn("!isRemoteHost() && e.getErrorCode() == 401", self.http)
        self.assertIn("!isRemoteHost() && HttpsURLConnection.getDefaultHostnameVerifier()", self.http)
        self.assertIn(".followRedirects(false).followSslRedirects(false)", self.http)
        policy = self.http.split("if (serverCert == null || !baseUrl.isHttps()", 1)[1].split("HttpUrl completeUrl =", 1)[0]
        self.assertIn("baseUrl.port() != DEFAULT_HTTPS_PORT", policy)
        self.assertIn("RemoteSockets.systemRoute(homeContext, vpn, baseUrl.host())", policy)
        self.assertIn("vpn.getSocketFactory()", policy)
        self.assertIn(".eventListener(homeProgress)", policy)
        self.assertIn(".retryOnConnectionFailure(false)", policy)
        for endpoint in ("serverinfo", "applist", "launch", "resume"):
            self.assertIn(f'"{endpoint}".equals(path)', policy)
        for endpoint in ("pair", "unpair", "cancel"):
            self.assertNotIn(f'"{endpoint}".equals(path)', policy)

    def test_stream_rechecks_identity_and_route(self):
        self.assertIn("host.uuid.equals(saved.getString", self.home)
        self.assertIn("cert.equals(savedCertificate(saved))", self.home)
        self.assertLess(self.conn.index("isTrustedRemoteHost("), self.conn.index("h.launchApp("))
        self.assertIn('"rtspenc://" + context.serverAddress.address + ":48010"', self.conn)
        self.assertLess(self.conn.index("RemoteNetwork.requireRoute("), self.conn.index("MoonBridge.startConnection("))
        self.assertIn("remoteStream ? 1024 : 1392", self.game)
        self.assertIn("remoteStream ? StreamConfiguration.STREAM_CFG_REMOTE : StreamConfiguration.STREAM_CFG_AUTO", self.game)
        route = (JAVA / "RemoteNetwork.java").read_text(encoding="utf-8")
        for item in ("TRANSPORT_VPN", "route.matches(peer)", "RouteInfo.RTN_UNICAST",
                     "source.equals(address.getAddress())", "vpn.equals(manager.getActiveNetwork())"):
            self.assertIn(item, route)
        self.assertNotIn("bindProcessToNetwork(", route)

    def test_recovery_never_relaunches_or_interrupts_a_new_session(self):
        self.assertIn('savedInstanceState != null || getIntent().getBooleanExtra("homeResumeOnly"', self.game)
        self.assertIn("conn.requireExistingGame()", self.game)
        gate = self.conn.index("if (homeResumeOnly && h.getCurrentGame(serverInfo) != app.getAppId())")
        for verb in ("resume", "launch"):
            call = self.conn.index('h.launchApp(context, "' + verb + '"')
            self.assertLess(gate, call)
            self.assertIn("if (homeStopped) return false;", self.conn[call-100:call])
        self.assertIn("conn.cancelPendingStart();", self.game)
        self.assertIn("if (client != null) client.cancelHomeCalls();", self.conn)
        self.assertLess(self.http.index("homeCall = call;"), self.http.index("Response response = call.execute();"))
        self.assertLess(self.conn.index("connectionAllowed.acquire();"), self.conn.index("if (!startApp())"))
        self.assertIn("if (!started) connectionAllowed.release();", self.conn)
        self.assertEqual(self.conn.count("connectionAllowed.release();"), 2)
        self.assertIn("displayedFailureDialog || !connecting) return;", self.game)
        self.assertIn("if (!homeOwnsCore) return;", self.conn)
        self.assertEqual(self.conn.count("homeOwnsCore = false;"), 2)
        self.assertLess(self.conn.index("homeOwnsCore = true;"), self.conn.index("MoonBridge.setupBridge("))
        result = self.game.split("private void returnToHost(", 1)[1].split("\n    }", 1)[0]
        self.assertIn("stopConnection();", result)
        self.assertNotIn("quitApp(", result)

    def test_panel_overlay_integration(self):
        panel = (JAVA / "GameControls.java").read_text(encoding="utf-8")
        decoder = (self.stage / "com/limelight" / FILES[-1]).read_text(encoding="utf-8")
        self.assertEqual(decoder.count("recordRenderedFrame();"), 2)
        self.assertNotIn("setDetailEnabled", decoder)
        self.assertIn("prefConfig.enablePerfOverlay = false;", self.game)
        self.assertIn("Math.min(requestedMetrics, 1)", self.game)
        self.assertIn('getIntent().getBooleanExtra("remoteStats", true)', self.game)
        self.assertLess(self.game.index("controls = new GameControls("), self.game.index("startRemoteStats();"))
        self.assertIn("controls::setPerformance", self.game)
        self.assertIn("performance.setSingleLine(true)", panel)
        self.assertIn("Gravity.TOP | Gravity.RIGHT", panel)
        self.assertIn('String[] names = {"隐藏", "显示"};', panel)
        self.assertNotIn('"详细"', panel)
        self.assertIn("remoteStats.setMode(mode)", self.game)
        self.assertIn("controls.hideForPip(true)", self.game)
        self.assertIn("controls.hideForPip(false)", self.game)
        self.assertIn("controlsHandler.removeCallbacksAndMessages(null)", self.game)
        self.assertIn("if (controls == null || !controls.back()) super.onBackPressed();", self.game)
        self.assertIn("if (multi || !isShown() || isOpen()) return;", panel)
        self.assertEqual(panel.count("host.quit();"), 1)
        self.assertIn('host.quit();', panel.split('key(actions, "确认退出"', 1)[1].split("private void", 1)[0])
        self.assertIn("shade.setVisibility(GONE)", panel)
        self.assertIn("if (!connected || !canRecover() || quitRequested) return;", self.game)
        self.assertLess(self.game.index("if (quitRequested && connected)"), self.game.index("RemoteRecovery.isNetworkLoss("))

    def test_gamepad_session_is_bound_to_a_sony_slot_and_foreground_only(self):
        handler = (self.stage / "com/limelight/binding/input/ControllerHandler.java").read_text(encoding="utf-8")
        self.assertIn("context.vendorId == 0x054c", handler)
        self.assertIn("context.productId == 0x0ce6 || context.productId == 0x0df2", handler)
        self.assertIn("homeTriggers.bind(context.controllerNumber, context.id)", handler)
        self.assertIn("homeTriggers.removed(deviceId)", handler)
        self.assertIn("controllerHandler.homeTriggers = homeTriggers", self.game)
        for method in ("protected void onPause()", "public void onUserLeaveHint()"):
            self.assertIn("homeTriggers.visible(false)", self.game.split(method, 1)[1].split("\n    }", 1)[0])
        for method in ("private void stopConnection()", "public void connectionTerminated(", "protected void onDestroy()"):
            self.assertIn("homeTriggers.end()", self.game.split(method, 1)[1].split("\n    }", 1)[0])
        self.assertIn("homeTriggers.visible(false)", self.game.split("isHidingOverlays = true;", 1)[1][:160])

    def test_dualsense_battery_uses_existing_worker_and_ignores_removed_contexts(self):
        handler = (self.stage / "com/limelight/binding/input/ControllerHandler.java").read_text(encoding="utf-8")
        panel = (JAVA / "GameControls.java").read_text(encoding="utf-8")
        self.assertIn("homeTriggers.onBattery(controls::setBattery)", self.game)
        self.assertIn("homeTriggers.onBattery(null)", self.game)
        self.assertNotIn("getBatteryState()", panel)
        self.assertEqual(handler.count("context.inputDevice.getBatteryState()"), 1)
        report = handler.split("private void reportPadBattery(", 1)[1].split("\n    }", 1)[0]
        for guard in ("!isDualSense(pad)", "mainThreadHandler.post(", "!pad.batteryStopped",
                      "inputDeviceContexts.get(pad.id) == pad", "reportBattery(pad.id, pad.controllerNumber"):
            self.assertIn(guard, report)
        self.assertIn("pad.batteryStopped", report)
        self.assertIn("batteryStopped = true;", handler)
        self.assertIn("isDualSense(InputDeviceContext.this) ? 30000 : BATTERY_RECHECK_INTERVAL_MS", handler)
        self.assertIn("reportPadBattery(context, PadBattery.UNKNOWN)", handler)
        self.assertIn("currentBatteryStatus == BatteryState.STATUS_CHARGING", handler)
        self.assertIn("conn.sendControllerBatteryEvent(", handler)

    def test_physical_profiles_arrive_before_overlay_and_only_ordinary_triggers_refresh(self):
        handler = (self.stage / "com/limelight/binding/input/ControllerHandler.java").read_text(encoding="utf-8")
        started = self.game.split("connected = true;", 1)[1]
        self.assertLess(started.index("controllerHandler.onInputReady()"), started.index("attachControls();"))
        ready = handler.split("void onInputReady()", 1)[1].split("inputReady = true;", 1)[0]
        self.assertIn("assignControllerNumberIfNeeded(device)", ready)
        self.assertIn("assignControllerNumberIfNeeded(usbDeviceContexts.valueAt(i))", ready)
        self.assertLess(handler.index("triggerRefresh.beforeArrival("), handler.index("context.sendControllerArrival()"))
        self.assertIn("isDualSense(this) ? MoonBridge.LI_CTYPE_PS : MoonBridge.LI_CTYPE_XBOX", handler)
        self.assertIn("MoonBridge.LI_CTYPE_XBOX, device.getSupportedButtonFlags()", handler)
        self.assertIn("if (isPhysicalPad(context)) active &= ~(1 << context.controllerNumber)", handler)
        packet = handler.split("void sendControllerInputPacket(", 1)[1].split("private final int REMAP_IGNORE", 1)[0]
        self.assertLess(packet.index("!inputReady"), packet.index("assignControllerNumberIfNeeded"))
        self.assertEqual(packet.count("physicalHeld = true;"), 2)
        self.assertEqual(packet.count("&& !isDualSense(context)"), 2)
        self.assertGreater(packet.index("inputMap |= defaultContext.inputMap"), packet.rindex("physicalHeld = true;"))
        self.assertEqual(packet.count("TriggerRefresh.peak("), 6)
        self.assertEqual(handler.count("triggerRefresh.send("), 3)
        self.assertNotIn("conn.sendControllerInput(", handler)
        for side in ("leftTrigger", "rightTrigger"):
            self.assertIn(f"if (context.{side}AxisUsed) context.{side} = TriggerRefresh.axis(", handler)
        self.assertIn("triggerRefresh.stop();", handler)
        self.assertIn("setTriggerRefreshVisible(hasFocus && controlsActive())", self.game)
        self.assertEqual(self.game.count("setTriggerRefreshVisible(false)"), 3)

    def test_exit_uses_only_the_active_stream_and_can_be_interrupted(self):
        java = shutil.which("java") or ROOT.parent / "串流项目/build/android-tools/jdk-17.0.21.1+2/bin/java.exe"
        if not Path(java).is_file():
            self.skipTest("JDK required")
        active = self.game[self.game.index("private boolean controlsActive()"):self.game.index("private void attachControls()")]
        request = self.game[self.game.index("private void requestGameExit()"):self.game.index("private void detachControls()")]
        source = self.stage / "Exit.java"
        source.write_text("""
class Exit {
    boolean connected = true, homeForeground = true, quitRequested, displayedFailureDialog, isHidingOverlays;
    boolean isDestroyed() { return false; }
    boolean isFinishing() { return false; }
    boolean isInPictureInPictureMode() { return false; }
    static class Toast {
        static int LENGTH_SHORT, LENGTH_LONG;
        static Toast makeText(Exit ctx, String text, int length) {return new Toast();}
        void show(){}
    }
    static class KeyboardPacket {static final byte KEY_DOWN = 3, KEY_UP = 4;}
    Exit conn = this, controlsHandler = this;
    Runnable scheduled;
    String keys = "";
    void sendKeyboardInput(short k, byte direction, byte modifiers, byte flags) {
        check(flags == 0 && modifiers == 0);
        keys += Integer.toHexString(k & 65535) + direction + " ";
    }
    void postDelayed(Runnable f, int delay) {
        check(scheduled == null && (delay == 100 || delay == 12000));
        scheduled = f;
    }
    void fire(){Runnable f = scheduled; scheduled = null; f.run();}
    static void check(boolean ok) {if(!ok) throw new AssertionError();}
""" + active + request + """
    public static void main(String[] args) {
        Exit e = new Exit();
        e.connected = false;
        e.requestGameExit();
        check(e.keys.isEmpty() && e.scheduled == null);
        e.connected = true;
        e.requestGameExit();
        e.requestGameExit();
        check(e.keys.equals("80863 80864 "));
        e.homeForeground = false;
        e.fire();
        check(!e.quitRequested && e.keys.equals("80863 80864 ") && e.scheduled == null);
        e = new Exit();
        e.requestGameExit();
        e.fire();
        e.requestGameExit();
        check(e.quitRequested && e.keys.equals("80863 80864 80873 80874 "));
        e.fire();
        check(!e.quitRequested && e.scheduled == null && e.connected);
    }
}
""", encoding="utf-8")
        subprocess.run([str(java), "-Dfile.encoding=UTF-8", "--source", "17", str(source)], check=True)

    def test_start_stop_race(self):
        """Run the actual patched semaphore/ownership blocks against controllable HTTP and JNI."""
        java = shutil.which("java") or ROOT.parent / "串流项目/build/android-tools/jdk-17.0.21.1+2/bin/java.exe"
        if not Path(java).is_file():
            self.skipTest("JDK required")
        c = self.conn
        fields = c[c.index("private boolean homeResumeOnly;"):c.index("public void requireExistingGame")]
        stop = c[c.index("public void stop()"):c.index("private InetAddress resolveServerAddress")]
        start = c[c.index("public void run() {", c.index("public void start(final AudioRenderer")):]
        wrapper = start[:start.index("context.connListener = connectionListener;")]
        acquire = start[start.index("synchronized (homeOwner)"):start.index("MoonBridge.setupBridge(")]
        complete = start[start.index("if (ret != 0) {"):start.index("}).start();")]
        source = self.stage / "Race.java"
        source.write_text("""
import java.util.concurrent.*;
class Race implements Runnable {
    static final Semaphore connectionAllowed = new Semaphore(1);
    static void check(boolean ok) { if (!ok) throw new AssertionError(); }
    static class MoonBridge {
        static int stopped, interrupted;
        static void interruptConnection(){ interrupted++; }
        static void stopConnection(){ stopped++; }
        static void cleanupBridge(){}
    }
    static class NvHTTP {
        CountDownLatch done = new CountDownLatch(1);
        void cancelHomeCalls() { done.countDown(); }
    }
    Race context = this, connectionListener = this, streamConfig = this;
    Race getApp(){ return this; }
    String getAppName(){ return "test"; }
    void stageFailed(String n, int i, int j){ throw new AssertionError(); }
    CountDownLatch http = new CountDownLatch(1);
    int ret;
    boolean pending;
""" + fields + stop + wrapper + """
        NvHTTP h = new NvHTTP();
        homeClient = h;
        if (homeStopped) return;
        http.countDown();
        if (pending) {
            try { check(h.done.await(2, TimeUnit.SECONDS)); }
            catch (InterruptedException e){ throw new AssertionError(e); }
        }
        synchronized (MoonBridge.class) {
""" + acquire + complete + """
    public static void main(String[] args) throws Exception {
        Race old = new Race(), waiting = new Race(), failed = new Race(), current = new Race();
        old.run();
        check(old.started && connectionAllowed.availablePermits() == 0);
        Thread thread = new Thread(waiting);
        thread.start();
        long until = System.nanoTime() + 2000000000L;
        while (!connectionAllowed.hasQueuedThreads() && System.nanoTime() < until) Thread.yield();
        check(connectionAllowed.hasQueuedThreads() && waiting.http.getCount() == 1);
        waiting.stop();
        old.stop();
        thread.join(2000);
        check(!thread.isAlive() && waiting.http.getCount() == 1 && connectionAllowed.availablePermits() == 1);
        Race pending = new Race();
        pending.pending = true;
        Thread call = new Thread(pending);
        call.start();
        check(pending.http.await(2, TimeUnit.SECONDS));
        pending.stop();
        call.join(1000);
        check(!call.isAlive() && !pending.started && connectionAllowed.availablePermits() == 1);
        failed.ret = -1;
        failed.run();
        check(!failed.started && connectionAllowed.availablePermits() == 1);
        current.run();
        old.stop();
        failed.stop();
        check(MoonBridge.interrupted == 1 && MoonBridge.stopped == 1 && connectionAllowed.availablePermits() == 0);
        current.stop();
        current.stop();
        check(MoonBridge.interrupted == 2 && MoonBridge.stopped == 2 && connectionAllowed.availablePermits() == 1);
    }
}
""", encoding="utf-8")
        subprocess.run([str(java), "-Dfile.encoding=UTF-8", "--source", "17", str(source)], check=True, timeout=15)

    def test_probe_never_launches_or_pairs(self):
        run = self.home.split("@Override public void run()", 1)[1].split("catch (InterruptedException", 1)[0]
        self.assertLess(run.index("if (testOnly && !remote)"), run.index("Intent intent = prepare();"))
        self.assertIn("if (!testOnly) HomeRenderer.ensureReady(context);", run)
        self.assertIn("listener.onChecked(result)", run)
        self.assertIn("} else post(true, () -> listener.onReady(intent));", run)
        self.assertIn("if (remote && http.homeProgress.tryOtherRoute())", self.home)
        self.assertIn("http.homeProgress.verified(ip)", self.home)
        self.assertIn("http.homeProgress.timeout()", self.home)
        self.assertNotIn("tryOtherRoute(", self.conn)

    def test_remote_timeout_phases_and_fallback(self):
        java = shutil.which("java") or ROOT.parent / "串流项目/build/android-tools/jdk-17.0.21.1+2/bin/java.exe"
        if not Path(java).is_file():
            self.skipTest("JDK required")
        # Compile the actual observer with a deterministic clock and stand-ins for
        # OkHttp event argument types. No external connection is made.
        code = (JAVA / "RemoteProgress.java").read_text(encoding="utf-8")
        code = code[code.index("public final class RemoteProgress"):].replace("@Override ", "")
        source = self.stage / "CheckEvents.java"
        source.write_text("""
class CheckEvents {
    static void check(boolean value) { if (!value) throw new AssertionError(); }
    public static void main(String[] args) {
        RemoteProgress trace = new RemoteProgress();
        String ip = "100.66.0.42";
        check(trace.begin(ip, "serverinfo"));
        check(trace.timeout().contains("TCP 47984"));
        check(trace.tryOtherRoute());
        check(!trace.begin(ip, "serverinfo"));
        trace.secureConnectStart(null);
        check(!trace.tryOtherRoute() && trace.timeout().contains("TLS"));
        trace.secureConnectEnd(null, null);
        check(!trace.tryOtherRoute() && trace.timeout().contains("等待电脑响应"));
        trace.responseHeadersEnd(null, null);
        check(trace.timeout().contains("接收数据"));
        check(!trace.begin(ip, "applist"));
        check(trace.timeout().contains("游戏列表") && trace.timeout().contains("TCP 47984"));
        check(new RemoteProgress().begin(ip, "serverinfo"));
        trace.verified(ip);
        check(!new RemoteProgress().begin(ip, "launch"));
        check(new RemoteProgress().begin("100.66.0.43", "launch"));
    }
}
class EventListener {}
class Call {}
class Handshake {}
class Response {}
class SystemClock { static long elapsedRealtime() { return 100; } }
""" + code.replace("public final class", "final class"), encoding="utf-8")
        subprocess.run([str(java), "-Dfile.encoding=UTF-8", str(source)], check=True)

    def test_address_boundaries_and_session_limits(self):
        # Exercise the exact Java predicates and staged quality block without Android stubs.
        java = shutil.which("java") or ROOT.parent / "串流项目/build/android-tools/jdk-17.0.21.1+2/bin/java.exe"
        if not Path(java).is_file():
            self.skipTest("Install JDK 17 to run the isolated Java checks")
        predicates = self.home[self.home.index("public static boolean isHomeAddress"):
                               self.home.index("public static boolean isTrustedRemoteHost")]
        limits = self.game[self.game.index("if (remoteStream &&"):self.game.index("if (remoteStream) {\n            boolean adaptive")]
        source = self.stage / "Check.java"
        source.write_text("""
class Check {
    """ + predicates + """
    int width, height, fps, bitrate;
    boolean saver;
    Check getIntent() { return this; }
    boolean getBooleanExtra(String key, boolean otherwise) {
        if (!key.equals("remoteDataSaver") || otherwise) throw new AssertionError();
        return saver;
    }
    void configure(boolean remoteStream) {
        Check prefConfig = this;
        """ + limits + """
    }
    void expect(boolean remote, boolean save, int w, int h, int f, int b, int ew, int eh, int ef, int eb) {
        width = w; height = h; fps = f; bitrate = b; saver = save;
        configure(remote);
        if (width != ew || height != eh || fps != ef || bitrate != eb) throw new AssertionError();
    }
    public static void main(String[] args) {
        for (String ip : new String[]{"100.64.0.1", "100.127.255.254", "100.91.12.253", "100.115.94.0",
                                    "100.100.101.100", "100.101.102.104"}) {
            if (!isRemoteAddress(ip) || isHomeAddress(ip)) throw new AssertionError(ip);
        }
        for (String ip : new String[]{null, "", "100.64.0.0", "100.127.255.255",
                    "100.63.255.255", "100.128.0.0", "100.64.256.1",
                    "100.100.0.1", "100.100.100.100", "100.100.100.255", "100.115.92.0",
                    "100.115.93.255", "100.101.102.103", "100.64.00.9", "100.64.1.2:47984",
                    "100.64.1.2 ", " 100.64.1.2", "100.64.1", "100.64.1.2.example", "127.0.0.1",
                    "192.168.1.1", "100.64.1.256", "example.com", "::ffff:100.64.1.2"}) {
            if (isRemoteAddress(ip)) throw new AssertionError(ip);
        }
        if (!isHomeAddress("192.168.1.1") || !isHomeAddress("192.168.1.254")
                || isHomeAddress("192.168.1.255") || isHomeAddress("192.168.2.1")) throw new AssertionError();
        Check c = new Check();
        c.expect(false, true, 1920,1080,120,20000, 1920,1080,120,20000);
        c.expect(true, false, 1920,1080,120,20000, 1920,1080,120,20000);
        c.expect(true, true, 1920,1080,120,20000, 1280,720,60,8000);
        c.expect(true, true, 3840,2160,30,5000, 1280,720,30,5000);
        c.expect(true, true, 640,360,30,3000, 640,360,30,3000);
        c.expect(true, true, 2560,1080,90,12000, 1280,540,60,8000);
    }
}
""", encoding="utf-8")
        subprocess.run([str(java), "-Dfile.encoding=UTF-8", "--source", "17", str(source)], check=True)


if __name__ == "__main__":
    unittest.main()
