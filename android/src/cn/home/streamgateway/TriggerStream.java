package cn.home.streamgateway;

import java.io.IOException;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

/**
 * One controller binding. The caller supplies a single serial executor shared
 * across sessions: the old pad is released before another session can open it.
 * No Bluetooth or waiting on Moonlight's callback or the Android main thread.
 */
final class TriggerStream {
    private static final int LEFT = 8, RIGHT = 4;
    private final int slot;
    private final TriggerPulse.Pad pad;
    private final ScheduledExecutorService worker;
    private boolean stopped, queued;
    private int flags, leftType, rightType;
    private byte[] left, right;
    private volatile int effects;
    private volatile String error;
    // Only accessed on the serial worker.
    private boolean opened, attempted;
    private int sequence;

    TriggerStream(int slot, TriggerPulse.Pad pad, ScheduledExecutorService worker) {
        this.slot = slot;
        this.pad = pad;
        this.worker = worker;
    }

    synchronized void accept(int index, int mask, int lt, int rt, byte[] l, byte[] r) {
        if (stopped || index != slot || index < 0 || index >= 16
                || mask < 0 || mask > 255 || (mask & (LEFT | RIGHT)) == 0) return;
        // 0x5503 is a partial update. Coalesce each side independently, including
        // Off. A delayed HID service must never replay a backlog of old actions.
        if ((mask & LEFT) != 0) {
            leftType = lt;
            left = l != null && l.length == 10 ? l.clone() : null;
        }
        if ((mask & RIGHT) != 0) {
            rightType = rt;
            right = r != null && r.length == 10 ? r.clone() : null;
        }
        flags |= mask & (LEFT | RIGHT);
        if (!queued) {
            queued = true;
            worker.execute(this::flush);
        }
    }

    private void flush() {
        try {
            synchronized (this) { if (stopped) return; }
            if (!opened) {
                pad.open();
                opened = true;
            }
            byte[] packet;
            synchronized (this) {
                if (stopped) return;
                packet = DualSenseReport.buildGame(flags, leftType, rightType, left, right, sequence++);
                flags = 0;
            }
            attempted = true;
            pad.send(packet);
            if (((packet[3] & RIGHT) != 0 && packet[13] != 5)
                    || ((packet[3] & LEFT) != 0 && packet[24] != 5)) effects++;
            synchronized (this) {
                if (!stopped && flags != 0) worker.schedule(this::flush, 4, TimeUnit.MILLISECONDS);
                else queued = false;
            }
        } catch (IOException | RuntimeException | LinkageError e) {
            error = e instanceof IOException && e.getMessage() != null
                    ? e.getMessage() : "蓝牙输出不可用";
            stop();
        }
    }

    synchronized void stop() {
        if (stopped) return;
        stopped = true;
        flags = 0;
        worker.execute(this::release);
    }

    private void release() {
        try {
            if (attempted) {
                for (int i = 0; i < 2; i++) {
                    try {
                        pad.send(DualSenseReport.build(DualSenseReport.OFF, sequence++));
                        break;
                    } catch (IOException | RuntimeException | LinkageError e) {
                        if (i == 1) error = "解除失败，请重连手柄";
                    }
                }
            }
        } finally {
            pad.close();
        }
    }

    String status() {
        if (error != null) return error;
        int count = effects;
        return count == 0 ? "等待电脑发送扳机效果" : "已转发 " + count + " 次游戏效果";
    }
}
