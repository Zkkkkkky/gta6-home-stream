"""Exercise the actual trigger worker on a JVM with a deterministic fake Bluetooth pad."""
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "android/src/cn/home/streamgateway"
JDK = ROOT.parent / "串流项目/build/android-tools/jdk-17.0.21.1+2/bin"

PROBE = """
package cn.home.streamgateway;
import java.io.IOException;
import java.util.Arrays;
import java.util.concurrent.*;
import static cn.home.streamgateway.DualSenseReport.*;
import static java.util.concurrent.TimeUnit.*;

public class PulseProbe implements TriggerPulse.Pad, TriggerPulse.Listener {
    final TriggerPulse pulse = new TriggerPulse();
    final CountDownLatch reached = new CountDownLatch(1), resume = new CountDownLatch(1);
    final String scenario;
    final int mode;
    String events = "", error;
    long effectTime, releaseTime;
    int sent;
    boolean interrupted;

    PulseProbe(String scenario, int mode) {
        this.scenario = scenario;
        this.mode = mode;
    }

    void check(boolean ok) {
        if (!ok) throw new AssertionError(scenario + ": " + events + " error=" + error);
    }

    void pauseAt(String phase) {
        if (!scenario.equals(phase)) return;
        reached.countDown();
        try {
            check(resume.await(3, SECONDS));
        } catch (InterruptedException e) {
            throw new AssertionError(e);
        }
    }

    public void open() throws IOException {
        events += "open ";
        pauseAt("duringOpen");
        if (scenario.equals("openFailure")) throw new IOException("no pad");
        if (scenario.equals("nullMessage")) throw new IOException();
    }

    public String name() { return "pad"; }

    public void send(byte[] bytes) throws IOException {
        int index = sent++;
        int expected = index == 0 ? mode : OFF;
        check(Arrays.equals(bytes, build(expected, index)));
        if (expected == OFF) {
            events += "off ";
            releaseTime = System.nanoTime();
            check(bytes[3] == 0x0c && bytes[13] == 5 && bytes[24] == 5);
            if (scenario.equals("retry") && index == 1) throw new IOException("busy");
            if (scenario.equals("noRelease") || scenario.equals("allFailed")) {
                if (index == 1) throw new IllegalStateException();
                throw new LinkageError();
            }
        } else {
            events += "effect ";
            effectTime = System.nanoTime();
            pauseAt("duringSend");
            if (scenario.equals("sendFailure") || scenario.equals("allFailed"))
                throw new IOException("send failed");
            if (scenario.equals("emptyMessage")) throw new IOException("");
            if (scenario.equals("unsupported")) throw new NoSuchMethodError();
        }
    }

    public void started(String pad) {
        check(pad.equals("pad"));
        events += "started ";
        reached.countDown();
        if (scenario.equals("listenerFailure")) throw new IllegalStateException();
        if (scenario.equals("retry") || scenario.equals("noRelease")) pulse.stop();
    }

    public void close() {
        events += "close ";
        if (scenario.equals("closeFailure")) throw new IllegalStateException();
        if (scenario.equals("closeLinkage") || scenario.equals("allFailed")) throw new LinkageError();
    }

    public void finished(String message) {
        events += "finished";
        error = message;
        interrupted = Thread.currentThread().isInterrupted();
    }

    void run(String expected, boolean failure) throws Exception {
        if (scenario.equals("before")) pulse.stop();
        FutureTask<Void> task = new FutureTask<>(() -> pulse.run(this, mode, this), null);
        Thread worker = new Thread(task);
        worker.setDaemon(true);
        worker.start();
        if (scenario.startsWith("during") || scenario.equals("stop") || scenario.equals("interrupt")) {
            check(reached.await(3, SECONDS));
            if (scenario.equals("interrupt")) worker.interrupt();
            else {
                pulse.stop();
                pulse.stop();
            }
            resume.countDown();
        }
        task.get(scenario.equals("timeout") ? 9 : 3, SECONDS);
        check(events.equals(expected + "close finished"));
        check(failure ? error != null && !error.trim().isEmpty() : error == null);
        if (scenario.equals("timeout")) {
            check(TriggerPulse.DURATION_MS == 4000);
            check(NANOSECONDS.toMillis(releaseTime - effectTime) >= 3950);
        }
        if (scenario.equals("interrupt")) check(interrupted);
        if (scenario.equals("sendFailure") || scenario.equals("allFailed"))
            check(error.contains("send failed"));
        if (scenario.equals("noRelease") || scenario.equals("allFailed"))
            check(error.contains("解除"));
    }

    public static void main(String[] args) throws Exception {
        String normal = "open effect started off ";
        switch (args[0]) {
            case "timeout":
                new PulseProbe("timeout", BOTH).run(normal, false);
                break;
            case "cancel":
                new PulseProbe("before", LEFT).run("", false);
                new PulseProbe("duringOpen", LEFT).run("open ", false);
                new PulseProbe("duringSend", RIGHT).run("open effect off ", false);
                new PulseProbe("stop", LEFT).run(normal, false);
                new PulseProbe("interrupt", RIGHT).run(normal, false);
                break;
            case "error":
                new PulseProbe("openFailure", RIGHT).run("open ", true);
                new PulseProbe("sendFailure", RIGHT).run("open effect off ", true);
                new PulseProbe("unsupported", LEFT).run("open effect off ", true);
                new PulseProbe("listenerFailure", BOTH).run(normal, true);
                break;
            case "cleanup":
                new PulseProbe("nullMessage", LEFT).run("open ", true);
                new PulseProbe("emptyMessage", RIGHT).run("open effect off ", true);
                new PulseProbe("closeFailure", OFF).run("open off off ", true);
                new PulseProbe("closeLinkage", OFF).run("open off off ", true);
                new PulseProbe("allFailed", BOTH).run("open effect off off ", true);
                break;
            case "release":
                new PulseProbe("off", OFF).run("open off off ", false);
                new PulseProbe("retry", LEFT).run(normal + "off ", false);
                new PulseProbe("noRelease", RIGHT).run(normal + "off ", true);
                break;
            default: throw new AssertionError(args[0]);
        }
    }
}
"""


class TriggerPulseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        suffix = ".exe" if os.name == "nt" else ""
        javac = JDK / ("javac" + suffix)
        if not javac.is_file():
            compiler = shutil.which(javac.name)
            if not compiler:
                raise unittest.SkipTest("A JDK is required for the offline trigger worker tests")
            javac = Path(compiler)
        cls.java = javac.with_name("java" + suffix)
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.stage = Path(tmp.name)
        probe = cls.stage / "PulseProbe.java"
        probe.write_text(PROBE, encoding="utf-8")
        subprocess.run([javac, "--release", "8", "-proc:none", "-encoding", "UTF-8",
                        "-d", cls.stage, SRC / "DualSenseReport.java", SRC / "TriggerPulse.java",
                        probe], cwd=cls.stage, check=True, timeout=30)

    def verify(self, scenario):
        subprocess.run([self.java, "-cp", self.stage, "cn.home.streamgateway.PulseProbe", scenario],
                       cwd=self.stage, check=True, timeout=12)

    def test_expiry_after_four_seconds(self):
        self.verify("timeout")

    def test_cancellation_and_interruption(self):
        self.verify("cancel")

    def test_open_send_and_callback_failures(self):
        self.verify("error")

    def test_missing_messages_and_cleanup_errors(self):
        self.verify("cleanup")

    def test_release_both_and_bounded_retries(self):
        self.verify("release")


if __name__ == "__main__":
    unittest.main()
