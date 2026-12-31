"""Run the production trigger refresh logic on a JVM with a deterministic clock."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "android/src/com/limelight/TriggerRefresh.java"

HARNESS = r"""
package com.limelight;

import java.util.ArrayList;
import java.util.List;
import java.util.PriorityQueue;
import static com.limelight.TriggerRefresh.axis;
import static com.limelight.TriggerRefresh.peak;

public class RefreshCheck implements TriggerRefresh.Clock, TriggerRefresh.Output {
    record Packet(int id, int mask, int buttons, int lt, int rt, int lx, int ly, int rx, int ry) {}
    record Task(long due, Runnable run) {}

    private final PriorityQueue<Task> tasks = new PriorityQueue<>((a,b) -> Long.compare(a.due(), b.due()));
    private final List<Packet> sent = new ArrayList<>();
    private final TriggerRefresh refresh = new TriggerRefresh(this, this);
    private long time = 12345;

    RefreshCheck() { refresh.visible(true); }
    public long now() { return time; }
    public void post(Runnable r, long ms) { tasks.add(new Task(time + ms, r)); }
    public void remove(Runnable r) { tasks.removeIf(t -> t.run() == r); }
    public void send(short id, short mask, int buttons, byte lt, byte rt, short lx, short ly, short rx, short ry) {
        sent.add(new Packet(id, mask & 0xffff, buttons, lt & 255, rt & 255, lx, ly, rx, ry));
    }

    private void advance(long ms) {
        long end = time + ms;
        int count = 0;
        while (!tasks.isEmpty() && tasks.peek().due() <= end) {
            assert ++count < 1000 : "refresh loop";
            Task t = tasks.remove();
            time = Math.max(time, t.due());
            t.run().run();
        }
        time = end;
    }

    private void input(Packet p, boolean physicalHeld) {
        int before = sent.size();
        refresh.send((short)p.id(), (short)p.mask(), p.buttons(), (byte)p.lt(), (byte)p.rt(),
                (short)p.lx(), (short)p.ly(), (short)p.rx(), (short)p.ry(), physicalHeld);
        assert sent.size() == before + 1 && sent.get(before).equals(p) : "input must send immediately: " + p;
    }

    private static Packet neutral(int id, int mask) { return new Packet(id, mask, 0, 0, 0, 0, 0, 0, 0); }
    private void idle() {
        int before = sent.size();
        advance(1000);
        assert sent.size() == before : "unexpected refresh " + sent.subList(before, sent.size());
        assert tasks.isEmpty() : "timer still active with no held trigger";
    }

    private static void conversion() {
        assert axis(-0.1f) == 0 && axis(0) == 0;
        assert axis(Float.NaN) == 0;
        assert (axis(0.5f) & 255) == 127;
        assert (axis(1) & 255) == 255 && (axis(1.005f) & 255) == 255 && (axis(2) & 255) == 255;
        for (int a = 0; a < 256; a++) for (int b = 0; b < 256; b++) {
            assert (peak((byte)a, (byte)b) & 255) == Math.max(a,b) : "peak " + a + ", " + b;
        }
    }

    private void holdAndRelease() {
        Packet full = new Packet(0, 1, 0x10203, 255, 255, -32768, 32767, -1234, 1234);
        input(full, true);
        for (int i = 1; i <= 250; i++) {
            advance(39);
            assert sent.size() == i;
            advance(1);
            assert sent.size() == i + 1 && sent.get(i).equals(full) : "lost full pressure at tick " + i;
        }
        Packet rightOnly = new Packet(0, 1, 2, 0, 164, 13, -41, 20, -17);
        input(rightOnly, true);
        advance(40);
        assert sent.size() == 253 && sent.get(252).equals(rightOnly);
        Runnable late = tasks.element().run();
        input(neutral(0, 1), false);
        int n = sent.size();
        time += 100; // a task already dispatched when the release arrived
        late.run();
        assert sent.size() == n;
        idle();
        input(full, false); // touch overlay alone must not arm the hardware timer
        idle();
        input(full, true);
        input(neutral(0, 1), true); // zero trigger fields must also disarm
        idle();
    }

    private void moving() {
        Packet latest = null;
        for (int i = 0; i < 100; i++) {
            latest = new Packet(0, 1, i, 193, 255, -i, i, 400+i, -800-i);
            input(latest, true);
            if (i != 99) advance(9);
        }
        assert sent.size() == 100 : "extra packets while moving";
        advance(39);
        assert sent.size() == 100;
        advance(1);
        assert sent.size() == 101 && sent.get(100).equals(latest) : "stale controls";
        input(new Packet(0, 1, 0, 0, 75, 1, 2, 3, 4), false);
        idle();
    }

    private void masks() {
        Packet a = new Packet(0, 3, 1, 255, 0, 1, 2, 3, 4);
        Packet b = new Packet(1, 3, 2, 0, 255, 5, 6, 7, 8);
        input(a, true);
        input(b, true);
        advance(40);
        assert sent.size() == 4 && sent.subList(2, 4).containsAll(List.of(a, b)) : sent;
        Packet remaining = new Packet(0, 1, 1, 255, 0, 1, 2, 3, 4);
        input(remaining, true); // slot 1 disappears, no separate key-up event
        advance(80);
        assert sent.size() == 7 && sent.get(5).equals(remaining) && sent.get(6).equals(remaining) : sent;
        input(neutral(0, 0), false);
        idle();
    }

    private void lifecycle() {
        Packet a = new Packet(0, 3, 7, 255, 105, 1, -2, 4, -5);
        Packet b = new Packet(1, 3, 8, 35, 255, 6, 7, -8, -9);
        input(a, true);
        input(b, true);
        Runnable late = tasks.element().run();
        refresh.visible(false);
        refresh.visible(false);
        assert sent.size() == 4 && sent.subList(2,4).containsAll(List.of(neutral(0,3), neutral(1,3))) : sent;
        refresh.visible(true);
        late.run();
        assert sent.size() == 4;
        idle();
        input(a, true);
        late = tasks.element().run();
        refresh.stop();
        refresh.stop();
        refresh.visible(true);
        late.run();
        assert sent.size() == 6 && sent.get(5).equals(neutral(0,3)) : sent;
        refresh.send((short)0, (short)1, 0, (byte)255, (byte)0, (short)0, (short)0, (short)0, (short)0, true);
        assert sent.size() == 6;
        idle();
    }

    private void slotReuse() {
        Packet a = new Packet(15, 0x8000, 7, 255, 0, 1, -2, 4, -5);
        Packet b = new Packet(15, 0x8000, 8, 0, 255, 6, 7, -8, -9);
        input(a, true);
        Runnable pending = tasks.element().run();
        advance(20);
        refresh.clear((short)15);
        refresh.clear((short)15);
        assert sent.size() == 2 && sent.get(1).equals(neutral(15, 0x8000));
        input(b, true);
        advance(20);
        pending.run(); // old key's callback was already dequeued before clear()
        assert sent.size() == 3 && tasks.size() == 1;
        time += 300; // simulated slow looper; do not catch up in a burst
        advance(0);
        assert sent.size() == 4 && sent.get(3).equals(b);
        input(neutral(0, 1), false); // clear the high bit in the signed mask
        idle();
    }

    private void arrivalOrder() {
        Packet touch = new Packet(0, 3, 2, 0, 255, 7, 0, 0, 0);
        Packet other = new Packet(1, 3, 4, 133, 0, 1, 2, 3, 4);
        Packet physical = new Packet(0, 3, 8, 129, 64, 0, 0, 5, 6);
        input(touch, false);
        refresh.beforeArrival((short)1, (short)3);
        assert sent.equals(List.of(touch)) : "initial mask alone must not release slot 1";
        input(other, true);
        refresh.beforeArrival((short)0, (short)3);
        assert sent.equals(List.of(touch, other, neutral(0, 2))) : "remove only the OSC slot: " + sent;
        advance(40);
        assert sent.size() == 4 && sent.get(3).equals(other) : "other held slot lost its mask";
        input(physical, true);
        advance(40);
        assert sent.size() == 7 && sent.subList(5, 7).containsAll(List.of(physical, other)) : sent;
        input(neutral(0, 2), false);
        refresh.beforeArrival((short)0, (short)3);
        assert sent.size() == 8 : "an explicitly removed slot needs no second release";
    }

    private void arrivalCancelsOldTimer() {
        input(new Packet(0, 1, 0, 255, 0, 0, 0, 0, 0), true);
        Runnable stale = tasks.element().run();
        refresh.beforeArrival((short)0, (short)1);
        assert sent.size() == 2 && sent.get(1).equals(neutral(0, 0));
        Packet next = new Packet(0, 1, 0, 0, 99, 0, 0, 0, 0);
        input(next, true);
        time += 40;
        stale.run();
        assert sent.size() == 3 && tasks.size() == 1 : "old pad timer survived arrival";
        advance(0);
        assert sent.size() == 4 && sent.get(3).equals(next);
        refresh.stop();
        refresh.beforeArrival((short)0, (short)1);
        assert sent.size() == 5 && sent.get(4).equals(neutral(0, 1)) : "arrival after stop";
        idle();
    }

    private void lateUsbReport() {
        input(new Packet(0, 3, 0, 255, 255, 0, 0, 0, 0), true);
        refresh.visible(false);
        refresh.send((short)0, (short)1, 0, (byte)255, (byte)82, (short)0, (short)0, (short)0, (short)0, true);
        assert sent.size() == 3 && sent.get(1).equals(neutral(0, 3)) && sent.get(2).equals(neutral(0, 1))
                : "late USB input must keep the mask change without reapplying pressure: " + sent;
        refresh.visible(true);
        idle();
    }

    public static void main(String[] args) {
        conversion();
        new RefreshCheck().holdAndRelease();
        new RefreshCheck().moving();
        new RefreshCheck().masks();
        new RefreshCheck().lifecycle();
        new RefreshCheck().slotReuse();
        new RefreshCheck().arrivalOrder();
        new RefreshCheck().arrivalCancelsOldTimer();
        new RefreshCheck().lateUsbReport();
    }
}
"""


class TriggerRefreshTest(unittest.TestCase):
    def test_production_refresh_on_jvm(self):
        self.assertTrue(SOURCE.is_file(), SOURCE)
        tools = ROOT.parent / "串流项目/build/android-tools"
        jdk = os.environ.get("JAVA_HOME")
        path = os.environ.get("PATH", "")
        if jdk:
            path = str(Path(jdk) / "bin") + os.pathsep + path
        for folder in tools.glob("jdk-17*"):
            path += os.pathsep + str(folder / "bin")
        java, javac = (shutil.which(name, path=path) for name in ("java", "javac"))
        if not java or not javac:
            self.skipTest("JDK 17 required")
        with tempfile.TemporaryDirectory() as tmp:
            check = Path(tmp, "RefreshCheck.java")
            check.write_text(HARNESS, encoding="utf-8")
            subprocess.run([javac, "--release", "17", "-proc:none", "-encoding", "UTF-8",
                            "-d", tmp, str(SOURCE), str(check)], check=True, timeout=30)
            subprocess.run([java, "-ea", "-cp", tmp, "com.limelight.RefreshCheck"], check=True, timeout=15)
