"""Offline launcher regression checks. No SDK, paired device or host required."""

from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "android/src"
MAIN = (SRC / "cn/home/streamgateway/MainActivity.java").read_text(encoding="utf-8")
HOME = (SRC / "com/limelight/HomeStream.java").read_text(encoding="utf-8")


def section(start, end, text=MAIN):
    first = text.index(start)
    return text[first:text.index(end, first)]


class ManualStartTests(unittest.TestCase):
    def test_only_button_can_request_a_game(self):
        for stale in ('"auto"', "autoPending", "automatic()", "打开时自动连接"):
            self.assertNotIn(stale, MAIN)
        self.assertIn('paired ? "开始游戏" : "配对电脑"', MAIN)
        self.assertEqual(MAIN.count("startActivityForResult(stream, PLAY)"), 1)
        self.assertEqual(MAIN.count("begin();"), 1)
        self.assertEqual(MAIN.count("home.connect(address());"), 1)
        self.assertIn("connect.setOnClickListener(v -> pressConnect())", MAIN)
        self.assertIn("begin();", section("private void pressConnect()", "@Override protected void onPause()"))
        create = section("protected void onCreate(", "private boolean controllerPresent()")
        self.assertIn("checkPending = state == null", create)
        self.assertNotIn("connect(", create)

    def test_address_and_mode_only_save_preferences(self):
        edit = section("private void selectMode(", "private void showAbout()")
        self.assertIn('setPositiveButton("保存", null)', edit)
        self.assertIn('putBoolean("useRemote", away)', edit)
        self.assertIn('putString(away ? "remoteAddress" : "address", ip)', edit)
        for trigger in ("begin(", "home.connect(", "pressConnect(", "postDelayed(", "startActivity"):
            self.assertNotIn(trigger, edit)
        probe = section("remoteTest.setOnClickListener(", "add(top, remoteTest")
        self.assertIn("action = Action.CHECK", probe)
        self.assertIn("home.connect(address(), true)", probe)

    def test_confirmed_pin_stops_before_app_lookup(self):
        auth = section("private Intent authenticatedGame(", "return new Intent(context, Game.class)", HOME)
        stop = auth.index("if (justPaired) return null;")
        self.assertLess(auth.index("!uuid.equals(host.uuid)"), stop)
        self.assertLess(stop, auth.index("readApps()"))
        paired = section("if (intent == null)", "if (!testOnly) HomeRenderer.ensureReady", HOME)
        self.assertIn("listener.onChecked(", paired)
        self.assertIn("return;", paired)
        self.assertNotIn("listener.onReady(", paired)

    def test_lifecycle_and_retry_behavior(self):
        # Execute the actual launcher methods with a fake activity, clock and handoff.
        java = shutil.which("java") or ROOT.parent / "串流项目/build/android-tools/jdk-17.0.21.1+2/bin/java.exe"
        if not Path(java).is_file():
            self.skipTest("JDK 17 is needed for the isolated Java lifecycle checks")
        state = section("private enum Action", "private AlertDialog cancelPrompt")
        actions = section("@Override protected void onNewIntent", "@Override protected void onPause")
        results = section("@Override public void onStatus", "private void refresh()")
        code = HARNESS.replace("/*STATE*/", state).replace("/*METHODS*/", actions + results)
        for name in ("RemoteRecovery", "StreamResolution"):
            helper = (SRC / ("com/limelight/" + name + ".java")).read_text(encoding="utf-8")
            code += helper[helper.index("public final class"):].replace("public final class", "final class")
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "Check.java"
            source.write_text(code, encoding="utf-8")
            subprocess.run([str(java), "-Dfile.encoding=UTF-8", "--source", "17", str(source)],
                           check=True, timeout=25)


HARNESS = """
class Check extends Activity {
    /*STATE*/
    /*METHODS*/
    final int PLAY = 901, RESULT_FIRST_USER = 1;
    final Runnable start = this::begin;
    final FakeHandler handler = new FakeHandler();
    final FakeHome home = new FakeHome();
    final FakeUpdates updates = new FakeUpdates();
    final FakeOptions options = new FakeOptions();
    boolean away, checkPending = true, retryAllowed;
    int starts;
    AlertDialog cancelPrompt;
    String address() { return "dummy"; }
    boolean remote() { return away; }
    void selectMode(boolean value) { away = value; }
    void startActivityForResult(Intent game, int request) {
        if (request != PLAY || !foreground) throw new AssertionError();
        starts++;
        retryAllowed = game.retry;
    }
    void refresh() {}
    void updateControls() {}
    void setIntent(Intent i) {}
    boolean isFinishing() { return false; }
    static class SystemClock { static long elapsedRealtime() { return 100000; } }
    static class FakeOptions { boolean getBoolean(String key, boolean fallback) { return fallback; } }
    static class FakeHandler {
        Runnable queued;
        void removeCallbacks(Runnable r) { queued = null; }
        void postDelayed(Runnable r, long delay) {
            if (queued != null || (delay != 12000 && delay != 1800 && delay != 3500
                    && delay != 6500 && delay != 10000)) throw new AssertionError("Unexpected timer");
            queued = r;
        }
        void fire() { Runnable r = queued; queued = null; if (r != null) r.run(); }
    }
    static class FakeHome {
        boolean paired;
        int calls, recoveries;
        boolean hasPairing() { return paired; }
        void connect(String ip) { calls++; }
        void recover(String ip) { calls++; recoveries++; }
        void cancel() {}
    }
    static class FakeUpdates {
        int checks;
        void resume() {}
        boolean active() { return false; }
        void interruptCheck() {}
        void check(String ip, boolean automatic) {
            if (!automatic) throw new AssertionError();
            checks++;
        }
        boolean result(int request, int result) { return false; }
    }
    static class AlertDialog {
        void dismiss() {}
        static class Builder {
            Builder(Check ctx) {}
            Builder setTitle(String s) { return this; }
            Builder setMessage(String s) { return this; }
            Builder setNegativeButton(String s, Object o) { return this; }
            Builder setPositiveButton(String s, java.util.function.BiConsumer<Object,Integer> o) { return this; }
            Builder setOnDismissListener(java.util.function.Consumer<Object> o) { return this; }
            AlertDialog show() { return new AlertDialog(); }
        }
    }
    static void expect(boolean ok) { if (!ok) throw new AssertionError(); }
    void lost() {
        onActivityResult(PLAY, RemoteRecovery.LOST, new Intent());
    }
    void resize(boolean remote) {
        away = remote;
        home.paired = true;
        onResume();
        pressConnect();
        Intent initial = new Intent();
        onReady(initial);
        expect(!initial.resumeOnly && initial.height == 0 && initial.metrics == -1);
        if (remote) {
            onActivityResult(PLAY, RemoteRecovery.ADAPT, new Intent());
            handler.fire();
            onReady(new Intent());
            expect(recovery.cap() == 5600);
        }
        long cooldown = recovery.allowChangeAt();
        int previous = home.recoveries;
        Intent selection = new Intent();
        selection.height = remote ? 540 : 1440;
        selection.metrics = 2;
        onActivityResult(PLAY, StreamResolution.CHANGE, selection);
        expect(busy && action == Action.RETRY);
        onActivityResult(PLAY, StreamResolution.CHANGE, selection); // duplicate
        handler.fire();
        expect(home.recoveries == previous + 1);
        Intent switched = new Intent();
        onReady(switched);
        expect(switched.resumeOnly && switched.height == selection.height && switched.metrics == 2);
        if (remote) {
            expect(switched.cap == 5600 && recovery.allowChangeAt() == cooldown);
            lost();
            handler.fire();
            Intent rejoined = new Intent();
            onReady(rejoined);
            expect(rejoined.resumeOnly && rejoined.height == 540 && rejoined.metrics == 2);
        }
        selection.height = 0;
        selection.metrics = 0;
        onActivityResult(PLAY, StreamResolution.CHANGE, selection);
        handler.fire();
        Intent automatic = new Intent();
        onReady(automatic);
        expect(automatic.height == 0 && automatic.metrics == 0 && automatic.resumeOnly);
        if (remote) expect(automatic.cap == 5600);
        onActivityResult(PLAY, -1, null);
        pressConnect();
        Intent fresh = new Intent();
        onReady(fresh);
        expect(fresh.metrics == -1 && fresh.height == 0 && !fresh.resumeOnly && fresh.cap == 0);
        selection.height = remote ? 1080 : 777;
        onActivityResult(PLAY, StreamResolution.CHANGE, selection);
        expect(handler.queued == null && !busy && action == Action.IDLE);
    }
    void interrupted() {
        away = home.paired = true;
        onResume();
        lost();
        handler.fire();
        expect(home.calls == 0);
        pressConnect();
        onReady(new Intent());
        lost();
        lost(); // duplicate callback while a retry is already queued
        expect(busy && action == Action.RETRY);
        expect(recovery.attempts() == 1);
        pressConnect(); // cancel while waiting
        handler.fire();
        expect(!busy && home.calls == 1 && home.recoveries == 0);
        pressConnect();
        onReady(new Intent());
        lost();
        handler.fire();
        expect(home.recoveries == 1);
        for (int i = 1; i < 5; i++) {
            onTransient("unavailable");
            handler.fire();
        }
        expect(!busy && action == Action.IDLE && home.recoveries == 4);
        pressConnect();
        onReady(new Intent());
        onActivityResult(PLAY, RemoteRecovery.ADAPT, new Intent());
        handler.fire();
        expect(home.recoveries == 5);
        Intent recovered = new Intent();
        onReady(recovered);
        expect(recovered.resumeOnly && recovered.cap == 5600);
        lost();
        onNewIntent(new Intent()); // do not restart on icon tap
        handler.fire();
        expect(!busy && home.recoveries == 5);
        pressConnect();
        onReady(new Intent());
        lost();
        foreground = false;
        handler.fire();
        onResume();
        handler.fire();
        expect(!busy && home.recoveries == 5);
    }
    void exercise(boolean remote) {
        away = remote;
        home.paired = true;
        onResume();
        onNewIntent(new Intent());
        updateFinished(true);
        updateFinished(false);
        onResume();
        handler.fire();
        expect(updates.checks == (remote ? 0 : 2) && starts == 0 && home.calls == 0);
        // Receiving a stale activity result after recreation must never restart a stream.
        onActivityResult(PLAY, RESULT_FIRST_USER, null);
        handler.fire();
        expect(home.calls == 0);
        if (!remote) {
            home.paired = false;
            pressConnect();
            expect(action == Action.PAIR && busy);
            onPin("1234");
            home.paired = true;
            onChecked("paired");
            onResume();
            expect(starts == 0 && !busy);
            // Re-pairing after a previously authorized computer changed must stop too.
            pressConnect();
            onPin("4321");
            onChecked("paired");
            expect(starts == 0 && action == Action.IDLE);
        }
        pressConnect();
        onReady(new Intent());
        expect(starts == 1 && retryAllowed);
        onActivityResult(PLAY, -1, null);
        onResume();
        handler.fire();
        expect(starts == 1 && !busy && action == Action.IDLE);
        pressConnect();
        onReady(new Intent());
        onActivityResult(PLAY, RESULT_FIRST_USER, null);
        onResume();
        expect(busy && handler.queued != null);
        handler.fire();
        onReady(new Intent());
        expect(starts == 3 && !retryAllowed);
        onActivityResult(PLAY, RESULT_FIRST_USER, null);
        expect(!busy && handler.queued == null);
        pressConnect();
        onReady(new Intent());
        onActivityResult(PLAY, RESULT_FIRST_USER, null);
        onNewIntent(new Intent());
        handler.fire();
        expect(!busy && action == Action.IDLE && starts == 4);
        pressConnect();
        foreground = false;
        onReady(new Intent());
        onResume();
        handler.fire();
        expect(!busy && starts == 4);
    }
    public static void main(String[] args) {
        new Check().exercise(false);
        new Check().exercise(true);
        new Check().interrupted();
        new Check().resize(false);
        new Check().resize(true);
    }
}
class Intent {
    static final String ACTION_MAIN = "main";
    String getAction() { return ACTION_MAIN; }
    boolean retry, resumeOnly;
    int cap, metrics = -1, height = -1;
    void putExtra(String name, boolean value) {
        if (name.equals("homeRetry")) retry = value;
        if (name.equals("homeResumeOnly")) resumeOnly = value;
    }
    void putExtra(String name, int value) {
        if (name.equals("remoteCap")) cap = value;
        if (name.equals("homeMetrics")) metrics = value;
        if (name.equals("homeResolution")) height = value;
    }
    void putExtra(String name, long value) {}
    long getLongExtra(String name, long value) { return 15000L; }
    int getIntExtra(String name, int value) {
        if (name.equals("remoteCap")) return 5600;
        if (name.equals("homeMetrics") && metrics >= 0) return metrics;
        if (name.equals("homeResolution")) return height;
        return value;
    }
}
abstract class Activity {
    protected void onResume() {}
    protected void onNewIntent(Intent i) {}
    protected void onActivityResult(int request, int result, Intent data) {}
    public abstract void onPin(String pin);
    public abstract void onStatus(String status);
    public abstract void onReady(Intent i);
    public abstract void onChecked(String detail);
    public abstract void onError(String detail);
    public abstract void onTransient(String detail);
}
"""


if __name__ == "__main__":
    unittest.main()
