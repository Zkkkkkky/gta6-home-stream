package com.limelight;

/** One bounded recovery budget per explicit play request, never persisted across launches. */
public final class RemoteRecovery {
    public static final int LOST = 4101, ADAPT = 4102;
    private static final int[] DELAYS = {1800, 3500, 6500, 10000};
    private static final int WINDOW_MS = 50000;
    private int attempts, changes, cap;
    private long until, lastChange;

    public static boolean isNetworkLoss(int code) {
        // ENet failure, video timeout, and Android's network/socket errno values.
        // A graceful end, protected content, decoder errors, and host shutdown
        // notifications must never cause an unattended launch.
        return switch (code) {
            case -1, -100, -101, 32, 50, 100, 101, 102, 103, 104, 107, 110, 111, 113 -> true;
            default -> false;
        };
    }

    public void reset() {
        attempts = changes = cap = 0;
        until = lastChange = 0;
    }

    public int cap() { return cap; }
    public int attempts() { return attempts; }
    // A button press gets a fresh transport window. Keep any adaptive limit,
    // change count and cooldown from this play session.
    public int beginResolutionChange(long now) {
        attempts = 0;
        return retry(now, 0, 0, false);
    }

    public boolean expired(long now) { return attempts > 0 && now >= until; }
    public long allowChangeAt() {
        if (changes >= 2) return Long.MAX_VALUE;
        return changes == 0 ? 0 : lastChange + 90000;
    }

    public int retry(long now, long played, int requested, boolean adaptation) {
        if (adaptation) {
            if (now < allowChangeAt() || requested <= 0) return -1;
            changes++;
            lastChange = now;
        }
        // A deliberate rate change is independently limited to two per play.
        // Give it its own recovery window even if a previous outage used all retries.
        // Count a subsequent outage separately after 30 s of continuous play.
        // Short flapping connections must still consume the original budget.
        if (adaptation || played >= 30000) attempts = 0;
        if (attempts == 0) until = now + WINDOW_MS;
        if (attempts >= DELAYS.length || now + DELAYS[attempts] >= until) return -1;
        if (requested > 0) cap = requested;
        return DELAYS[attempts++];
    }
}
