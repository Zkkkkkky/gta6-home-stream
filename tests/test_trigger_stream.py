"""Exercise TriggerStream on the JVM with a manual worker clock and no Android devices."""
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
import java.util.*;
import java.util.concurrent.*;

public class StreamProbe implements TriggerPulse.Pad {
    static final int L2 = 8, R2 = 4, SLOT = 3;
    static final byte[] FEEDBACK = {1, 0, 3, 0, 0, 0, 0, 0, 0, 0};
    static final byte[] WEAPON = {0x50, 0, 2, 0, 0, 0, 0, 0, 0, 0};

    static void check(boolean ok) { if (!ok) throw new AssertionError(); }

    // Separate immediate work from delayed flushes so stop/rebind races are reproducible.
    static class Queue extends ScheduledThreadPoolExecutor {
        final Deque<Runnable> ready = new ArrayDeque<>(), delayed = new ArrayDeque<>();
        Queue() { super(1); }
        public void execute(Runnable task) { ready.add(task); }
        public ScheduledFuture<?> schedule(Runnable task, long delay, TimeUnit units) {
            (delay > 0 ? delayed : ready).add(task);
            return null;  // The stream does not retain scheduled handles.
        }
        void run() { ready.remove().run(); }
        void tick() { delayed.remove().run(); }
        void idle() { check(ready.isEmpty() && delayed.isEmpty()); }
    }

    final Queue work;
    final TriggerStream stream;
    final List<byte[]> sent = new ArrayList<>();
    int opens, closes, failReleases;
    boolean failOpen, failSend;
    Runnable opening, sending;

    StreamProbe(Queue queue) {
        work = queue;
        stream = new TriggerStream(SLOT, this, queue);
    }
    public String name() { return "test"; }
    public void open() throws IOException {
        check(++opens == 1 && closes == 0);
        if (opening != null) opening.run();
        if (failOpen) throw new IOException("unavailable");
    }
    public void close() { check(++closes == 1); }
    public void send(byte[] frame) throws IOException {
        check(opens == 1 && closes == 0);
        sent.add(frame.clone());
        if (sent.size() == 1) {
            if (sending != null) sending.run();
            if (failSend) throw new IOException("send failed");
        } else if (failReleases > 0) {
            failReleases--;
            throw new IOException("release failed");
        }
    }
    void effect(int flags) { stream.accept(SLOT, flags, 0x21, 0x25, FEEDBACK, WEAPON); }
    void frame(int i, int flags, int left, int right) {
        byte[] b = sent.get(i);
        check(b.length == 78 && b[1] == (byte) (i << 4));
        check(b[3] == flags && b[24] == left && b[13] == right);
        if (left == 0x21) check(Arrays.equals(Arrays.copyOfRange(b, 25, 35), FEEDBACK));
        if (right == 0x25) check(Arrays.equals(Arrays.copyOfRange(b, 14, 24), WEAPON));
    }
    void release(int i) {
        check(Arrays.equals(sent.get(i), DualSenseReport.build(DualSenseReport.OFF, i)));
    }
    void closed(int count) {
        effect(12);  // Late native callback.
        stream.stop();
        work.idle();
        check(closes == 1 && sent.size() == count);
    }

    void filtering() {
        for (int index : new int[]{-1, 0, SLOT + 1, 16}) {
            stream.accept(index, 12, 0x21, 0x25, FEEDBACK, WEAPON);
            if (index < 0 || index >= 16)
                new TriggerStream(index, this, work).accept(index, 12, 0x21, 0x25, FEEDBACK, WEAPON);
        }
        for (int flags : new int[]{-1, 0, 0xf3, 268}) effect(flags);
        work.idle();
        check(opens == 0);
        effect(12);
        stream.stop();
        work.run();  // Cancelled before opening.
        work.run();
        closed(0);
        check(opens == 0);
    }

    void merge() {
        for (int i = 0; i < 100; i++) effect(R2);
        byte[] l = FEEDBACK.clone(), r = WEAPON.clone();
        stream.accept(SLOT, L2, 0x21, 5, l, null);
        stream.accept(SLOT, R2, 5, 0x25, null, r);
        Arrays.fill(l, (byte) 0);
        Arrays.fill(r, (byte) 0);
        check(opens == 0 && work.ready.size() == 1);
        sending = () -> {
            effect(12);
            stream.accept(SLOT, L2, 5, 5, null, null);  // Latest left wins, right stays.
        };
        work.run();
        frame(0, 12, 0x21, 0x25);
        check(work.ready.isEmpty() && work.delayed.size() == 1);
        work.tick();
        frame(1, 12, 5, 0x25);
        stream.accept(SLOT, R2, 0x21, 0x25, FEEDBACK, new byte[9]);
        work.run();
        frame(2, R2, 0, 5);
        check(stream.status().contains("2"));
        stream.stop();
        stream.stop();
        work.run();
        release(3);
        closed(4);
    }

    void rebind() {
        sending = () -> effect(R2);
        effect(L2);
        work.run();
        frame(0, L2, 0x21, 0);
        stream.stop();
        StreamProbe next = new StreamProbe(work);
        next.opening = () -> check(closes == 1 && sent.size() == 2);
        next.effect(R2);
        work.run();  // Old release queued before the new open.
        release(1);
        work.run();
        next.frame(0, R2, 0, 0x25);
        work.tick(); // Old delayed flush must do nothing after stop.
        closed(2);
        next.stream.stop();
        work.run();
        next.release(1);
        next.closed(2);
    }

    void cancelOpening() throws Exception {
        CountDownLatch entered = new CountDownLatch(1), finish = new CountDownLatch(1);
        opening = () -> {
            entered.countDown();
            try { check(finish.await(3, TimeUnit.SECONDS)); }
            catch (InterruptedException e) { throw new AssertionError(e); }
        };
        effect(L2);
        FutureTask<Void> task = new FutureTask<>(work.ready.remove(), null);
        new Thread(task).start();
        check(entered.await(3, TimeUnit.SECONDS));
        effect(R2);
        stream.stop();
        finish.countDown();
        task.get(3, TimeUnit.SECONDS);
        work.run();
        closed(0);
    }

    void failures() {
        failOpen = true;
        effect(12);
        work.run();
        work.run();
        closed(0);
        check(stream.status().contains("unavailable"));
        for (int failures = 0; failures <= 2; failures++) {
            StreamProbe p = new StreamProbe(work);
            p.failSend = true;
            p.failReleases = failures;
            p.sending = () -> p.effect(R2);
            p.effect(L2);
            work.run();
            work.run();
            p.release(1);
            if (failures > 0) p.release(2);
            p.closed(failures == 0 ? 2 : 3);
            check(p.stream.status().contains(failures == 2 ? "解除" : "send failed"));
        }
    }

    public static void main(String[] args) throws Exception {
        StreamProbe p = new StreamProbe(new Queue());
        switch (args[0]) {
            case "filter": p.filtering(); break;
            case "merge": p.merge(); break;
            case "rebind": p.rebind(); break;
            case "open": p.cancelOpening(); break;
            case "fail": p.failures(); break;
            default: throw new AssertionError(args[0]);
        }
    }
}
"""


class TriggerStreamTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        suffix = ".exe" if os.name == "nt" else ""
        javac = JDK / ("javac" + suffix)
        if not javac.is_file():
            compiler = shutil.which(javac.name)
            if not compiler:
                raise unittest.SkipTest("A JDK is required for the offline trigger stream tests")
            javac = Path(compiler)
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.stage = Path(tmp.name)
        probe = cls.stage / "StreamProbe.java"
        probe.write_text(PROBE, encoding="utf-8")
        cls.java = javac.with_name("java" + suffix)
        subprocess.run([javac, "--release", "8", "-proc:none", "-encoding", "UTF-8", "-d", cls.stage,
                        SRC / "DualSenseReport.java", SRC / "TriggerPulse.java", SRC / "TriggerStream.java",
                        probe], cwd=cls.stage, check=True, timeout=30)

    def verify(self, case):
        subprocess.run([self.java, "-cp", self.stage, "cn.home.streamgateway.StreamProbe", case],
                       cwd=self.stage, check=True, timeout=10)

    def test_slot_and_mask_filtering_cancel_before_open(self):
        self.verify("filter")

    def test_coalesce_each_side_and_copy_callback_buffers(self):
        self.verify("merge")

    def test_pause_rebind_release_order_and_late_flush(self):
        self.verify("rebind")

    def test_cancel_while_opening(self):
        self.verify("open")

    def test_open_and_send_errors_release_retries(self):
        self.verify("fail")


if __name__ == "__main__":
    unittest.main()
