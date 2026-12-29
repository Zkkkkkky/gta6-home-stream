package com.limelight;

/** Decisions are in kbps, milliseconds and parts per thousand. No Android state or timers. */
public final class RemoteQuality {
    private final int ceiling, current;
    private final boolean adaptive;
    private int baseRtt = Integer.MAX_VALUE;
    private int recent, samples, stable;
    private long last;

    public RemoteQuality(int ceiling, int requested, boolean adaptive) {
        this.ceiling = ceiling;
        this.adaptive = adaptive;
        current = adaptive && requested > 0 ? Math.min(ceiling, requested) : ceiling;
    }

    public int bitrate() { return current; }

    private int lower() {
        // Keep the user's own smaller cap, including low-bandwidth custom settings.
        return Math.min(current, Math.max(2000, current * 7 / 10));
    }

    // The encoder negotiates its bit rate per RTSP session. Never interrupt a healthy
    // stream to go back up. Apply gradual recovery on the next natural reconnect.
    public int nextBitrate() {
        if (!adaptive) return ceiling;
        if (stable >= 90) return Math.min(ceiling, current + Math.max(500, current / 4));
        if (Integer.bitCount(recent) >= 4) return lower();
        return current;
    }

    public boolean warning() { return adaptive && Integer.bitCount(recent) >= 4; }

    /** One observation per second. Return the new cap only for sustained congestion. */
    public int sample(long now, int rtt, int jitter, int frameLoss, int videoKbps, int packetLoss) {
        if (!adaptive) return 0;
        if (last != 0 && now - last < 650) return 0;
        if (last != 0 && now - last > 2500) {
            recent = samples = stable = 0;
            baseRtt = Integer.MAX_VALUE;
        }
        last = now;
        if (rtt > 0) baseRtt = Math.min(baseRtt, rtt);
        // Long geographical RTT alone is not congestion. Do not treat static or
        // black frames (low encoder output) as bandwidth loss.
        boolean queue = rtt >= 100 && rtt - baseRtt >= 55 && jitter >= 18;
        boolean damage = frameLoss >= 45 || packetLoss >= 45 ||
                (packetLoss >= 18 && (frameLoss >= 15 || jitter >= 30));
        boolean bad = damage || (queue && videoKbps >= current / 2);
        if (videoKbps > 0) samples++;
        recent = ((recent << 1) | (bad ? 1 : 0)) & 0xff;
        stable = !bad && videoKbps > 0 && rtt > 0 && jitter >= 0 && jitter < 18
                && frameLoss >= 0 && frameLoss < 10 && packetLoss >= 0 && packetLoss < 10 ? stable + 1 : 0;
        if (samples >= 8 && bad && Integer.bitCount(recent) >= 6 && lower() < current) return lower();
        return 0;
    }
}
