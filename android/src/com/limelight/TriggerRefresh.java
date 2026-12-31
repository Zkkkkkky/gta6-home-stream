package com.limelight;

/**
 * Some physical pads stop reporting once an axis settles, while the host's
 * virtual HID reader needs fresh reports. Repeat only the latest complete
 * packet for each held slot, without delaying actual input or simulating taps.
 */
public final class TriggerRefresh {
    public interface Clock {
        long now();
        void post(Runnable task, long delayMs);
        void remove(Runnable task);
    }

    public interface Output {
        void send(short id, short mask, int buttons, byte lt, byte rt,
                  short lx, short ly, short rx, short ry);
    }

    private static final long PERIOD_MS = 40;
    private final Clock clock;
    private final Output output;
    private final Held[] slots = new Held[16];
    private short mask;
    // A bit in the initial inventory does not mean this slot has sent input.
    private int reported;
    private boolean visible, stopped;

    public TriggerRefresh(Clock clock, Output output) {
        this.clock = clock;
        this.output = output;
    }

    // Trigger travel is an unsigned wire byte, unlike the signed stick axes.
    public static byte axis(float normalized) {
        if (!(normalized > 0)) return 0;
        return (byte) (Math.min(normalized, 1f) * 255);
    }

    public static byte peak(byte a, byte b) {
        return (a & 255) >= (b & 255) ? a : b;
    }

    private final class Held implements Runnable {
        final short id;
        int buttons;
        byte lt, rt;
        short lx, ly, rx, ry;
        long due;

        Held(short id) { this.id = id; }

        @Override public void run() {
            synchronized (TriggerRefresh.this) {
                // removeCallbacks cannot cancel a task already dequeued. A new
                // press in the same slot always has a different Held instance.
                if (slots[id] != this || stopped || !visible) return;
                long now = clock.now();
                if (now >= due) {
                    output.send(id, mask, buttons, lt, rt, lx, ly, rx, ry);
                    due = now + PERIOD_MS;
                }
                clock.post(this, due - now);
            }
        }
    }

    private void discard(int id, boolean release) {
        Held held = slots[id];
        if (held == null) return;
        slots[id] = null;
        clock.remove(held);
        if (release) output.send(held.id, mask, 0, (byte)0, (byte)0,
                                 (short)0, (short)0, (short)0, (short)0);
    }

    private void inventory(short active) {
        int removed = mask & ~active & 0xffff;
        mask = active;
        reported &= active & 0xffff;
        while (removed != 0) {
            discard(Integer.numberOfTrailingZeros(removed), false);
            removed &= removed - 1;
        }
    }

    // The host chooses a profile once, when a slot is allocated. A touch
    // packet may already have allocated the slot before a real pad arrived.
    public synchronized void beforeArrival(short id, short active) {
        if (stopped || id < 0 || id >= slots.length) return;
        int bit = 1 << id;
        if ((reported & bit) != 0) {
            send(id, (short)(active & ~bit), 0, (byte)0, (byte)0,
                    (short)0, (short)0, (short)0, (short)0, false);
        }
        inventory(active);
        reported |= bit;
    }

    // USB callbacks and Android UI events may arrive on different threads.
    // Serialize both with the timer so a release always wins over an old tick.
    public synchronized void send(short id, short active, int buttons, byte lt, byte rt,
                                  short lx, short ly, short rx, short ry, boolean physicalHeld) {
        if (stopped || id < 0 || id >= slots.length) return;
        inventory(active);
        reported |= active & (1 << id);
        // A late USB report can race focus loss. Forward mask changes, but
        // never reapply pressure after the foreground has been released.
        if (!visible && physicalHeld) lt = rt = 0;
        if (visible && physicalHeld && (lt != 0 || rt != 0) && (mask & (1 << id)) != 0) {
            Held held = slots[id];
            if (held == null) {
                slots[id] = held = new Held(id);
                clock.post(held, PERIOD_MS);
            }
            held.buttons = buttons;
            held.lt = lt;
            held.rt = rt;
            held.lx = lx;
            held.ly = ly;
            held.rx = rx;
            held.ry = ry;
            held.due = clock.now() + PERIOD_MS;
        } else {
            discard(id, false);
        }
        output.send(id, mask, buttons, lt, rt, lx, ly, rx, ry);
    }

    public synchronized void clear(short id) {
        if (id >= 0 && id < slots.length) discard(id, true);
    }

    public synchronized boolean isVisible() { return visible; }

    public synchronized void visible(boolean active) {
        visible = active && !stopped;
        if (!visible) {
            for (int i = 0; i < slots.length; i++) discard(i, true);
        }
    }

    public synchronized void stop() {
        visible(false);
        stopped = true;
    }
}
