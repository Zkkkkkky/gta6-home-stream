package com.limelight;

import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;

import com.limelight.nvstream.jni.MoonBridge;

import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.Consumer;

/** Per-session rendering stats for both routes. Only remote sessions sample video loss and bitrate. */
public final class RemoteStats {
    interface Listener {
        void sample(int rttMs, int jitterMs, int frameLossPermille, int videoKbps, int packetLossPermille);
    }

    // High and low uint32: expected and missing RTP video packets, respectively.
    private static native long packetStats();

    static final class Sample {
        final int fps, rtt, jitter, frameLoss, kbps, packetLoss;

        Sample(int fps, long timing, int frameLoss, int kbps, int packetLoss) {
            this.fps = fps;
            // ENet's smoothed control-channel RTT and RTT variation, both in ms.
            rtt = Math.max(-1, (int) (timing >>> 32));
            jitter = Math.max(-1, (int) timing);
            this.frameLoss = frameLoss;
            this.kbps = kbps;
            this.packetLoss = packetLoss;
        }

        String line() {
            return (fps < 0 ? "—" : Integer.toString(fps)) + " FPS  ·  "
                    + (rtt < 0 ? "—" : Integer.toString(rtt)) + " ms";
        }
    }

    static final class Window {
        private final AtomicInteger rendered = new AtomicInteger();
        private long started, packets, bytes, expectedFrames, missingFrames;
        private int previousFrame;
        private boolean seenFrame;

        void rendered() {
            rendered.incrementAndGet();
        }

        synchronized void start(long now, long baseline) {
            rendered.set(0);
            started = now;
            packets = baseline;
            bytes = expectedFrames = missingFrames = 0;
            seenFrame = false;
        }

        synchronized void video(int frame, int length, boolean picture) {
            // The JNI bridge submits SPS/PPS/VPS separately from the picture itself.
            // Count their bytes, but never count them as additional frames.
            if (length <= 0) return;
            bytes += length;
            if (!picture) return;
            int step = seenFrame ? frame - previousFrame : 1;
            if (step <= 0) return; // repeated or late frame, including repeated IDR units
            expectedFrames += step;
            missingFrames += step - 1;
            previousFrame = frame;
            seenFrame = true;
        }

        private static int loss(long missing, long expected) {
            if (expected <= 0 || missing < 0 || missing > expected) return -1;
            return (int) ((1000L * missing + expected / 2) / expected);
        }

        synchronized Sample finish(long now, long timing, long current) {
            long elapsed = now - started;
            int count = rendered.getAndSet(0);
            int fps = elapsed <= 0 ? -1 : (int) ((count * 1000L + elapsed / 2) / elapsed);
            int kbps = elapsed <= 0 ? -1 : (int) Math.min(Integer.MAX_VALUE, (bytes * 8 + elapsed / 2) / elapsed);
            int packetLoss = -1;
            if (current != -1L && packets != -1L) {
                // Subtract modulo 2^32. A negative signed delta would imply a counter
                // reset or more than 2 billion packets in one sample. Discard it.
                int expected = (int) (current >>> 32) - (int) (packets >>> 32);
                int missing = (int) current - (int) packets;
                packetLoss = loss(missing, expected);
            }
            Sample result = new Sample(fps, timing, loss(missingFrames, expectedFrames), kbps, packetLoss);
            bytes = expectedFrames = missingFrames = 0;
            // Keep the previous picture number across windows to catch boundary gaps.
            started = now;
            packets = current;
            return result;
        }
    }

    private final Window window = new Window();
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Runnable tick = this::measure;
    private final Listener listener;
    private final Consumer<String> display;
    private boolean displayStats, running, packetsSupported = true;
    private Sample last;

    RemoteStats(boolean displayStats, Listener listener, Consumer<String> display) {
        this.listener = listener;
        this.displayStats = displayStats;
        this.display = display;
    }

    public void recordRendered() {
        window.rendered();
    }

    public void recordVideo(int frame, int length, boolean picture) {
        if (listener != null) window.video(frame, length, picture);
    }

    private long packets() {
        if (listener == null || !packetsSupported) return -1;
        try {
            return packetStats();
        } catch (UnsatisfiedLinkError olderCore) {
            packetsSupported = false;
            return -1;
        }
    }

    void start() {
        if (running) return;
        running = true;
        window.start(SystemClock.elapsedRealtime(), packets());
        last = null;
        if (displayStats) display.accept(currentLine());
        main.postDelayed(tick, 1000);
    }

    void stop() {
        running = false;
        main.removeCallbacks(tick);
        display.accept(null);
    }

    private void measure() {
        if (!running) return;
        Sample s = window.finish(SystemClock.elapsedRealtime(), MoonBridge.getEstimatedRttInfo(), packets());
        last = s;
        if (displayStats) display.accept(s.line());
        if (listener != null) listener.sample(s.rtt, s.jitter, s.frameLoss, s.kbps, s.packetLoss);
        if (running) main.postDelayed(tick, 1000);
    }

    private String currentLine() {
        return last == null ? "— FPS  ·  — ms" : last.line();
    }

    void setMode(int mode) {
        displayStats = mode != 0;
        display.accept(running && displayStats ? currentLine() : null);
    }
}
