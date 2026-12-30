package com.limelight;

import android.graphics.drawable.GradientDrawable;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.widget.FrameLayout;
import android.widget.TextView;

import com.limelight.nvstream.jni.MoonBridge;

import java.util.Locale;

/** One remote Game session. Only recordVideo() runs on the decoder thread. */
public final class RemoteStats {
    interface Listener {
        void sample(int rttMs, int jitterMs, int frameLossPermille, int videoKbps, int packetLossPermille);
    }

    // High and low uint32: expected and missing RTP video packets, respectively.
    private static native long packetStats();

    static final class Sample {
        final int rtt, jitter, frameLoss, kbps, packetLoss;

        Sample(long timing, int frameLoss, int kbps, int packetLoss) {
            // ENet's smoothed control-channel RTT and RTT variation, both in ms.
            rtt = Math.max(-1, (int) (timing >>> 32));
            jitter = Math.max(-1, (int) timing);
            this.frameLoss = frameLoss;
            this.kbps = kbps;
            this.packetLoss = packetLoss;
        }
    }

    static final class Window {
        private long started, packets, bytes, expectedFrames, missingFrames;
        private int previousFrame;
        private boolean seenFrame;

        synchronized void start(long now, long baseline) {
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
            int kbps = elapsed <= 0 ? -1 : (int) Math.min(Integer.MAX_VALUE, (bytes * 8 + elapsed / 2) / elapsed);
            int packetLoss = -1;
            if (current != -1L && packets != -1L) {
                // Subtract modulo 2^32. A negative signed delta would imply a counter
                // reset or more than 2 billion packets in one sample. Discard it.
                int expected = (int) (current >>> 32) - (int) (packets >>> 32);
                int missing = (int) current - (int) packets;
                packetLoss = loss(missing, expected);
            }
            Sample result = new Sample(timing, loss(missingFrames, expectedFrames), kbps, packetLoss);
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
    private final TextView badge, performance, notification;
    private boolean detailed, displayStats;
    private boolean running, hidden, packetsSupported = true;
    private String stats = "", notice = "", report = "";

    RemoteStats(FrameLayout parent, TextView performance, TextView notification,
                boolean displayStats, Listener listener) {
        this.listener = listener;
        this.displayStats = displayStats;
        this.performance = performance;
        this.notification = notification;
        detailed = performance.getVisibility() == View.VISIBLE;
        badge = new TextView(parent.getContext());
        badge.setTextSize(11);
        badge.setTextColor(0xffebfffa);
        badge.setGravity(Gravity.CENTER);
        badge.setIncludeFontPadding(false);
        badge.setPadding(dp(8), dp(3), dp(8), dp(3));
        badge.setClickable(false);
        badge.setFocusable(false);
        badge.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        badge.setVisibility(View.GONE);
        GradientDrawable background = new GradientDrawable();
        background.setCornerRadius(dp(7));
        background.setColor(0x99071520);
        badge.setBackground(background);
        FrameLayout.LayoutParams layout = new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.WRAP_CONTENT, FrameLayout.LayoutParams.WRAP_CONTENT,
                Gravity.TOP | Gravity.CENTER_HORIZONTAL);
        layout.leftMargin = layout.rightMargin = dp(46);
        layout.topMargin = dp(6);
        // Keep the original performance view, notifications and controller above the badge.
        parent.addView(badge, parent.indexOfChild(performance), layout);
        notification.addOnLayoutChangeListener((v, l, t, r, b, ol, ot, or, ob) -> placeBadge());
    }

    private int dp(int value) {
        return Math.round(value * badge.getResources().getDisplayMetrics().density);
    }

    private void placeBadge() {
        if (detailed || badge.getVisibility() != View.VISIBLE) return;
        WindowInsets insets = badge.getRootWindowInsets();
        int top = insets == null ? 0 : insets.getInsets(WindowInsets.Type.displayCutout()
                | WindowInsets.Type.systemBars()).top;
        if (notification.getVisibility() == View.VISIBLE) top = Math.max(top, notification.getBottom());
        FrameLayout.LayoutParams layout = (FrameLayout.LayoutParams) badge.getLayoutParams();
        if (layout.topMargin != top + dp(6)) {
            layout.topMargin = top + dp(6);
            badge.setLayoutParams(layout);
        }
    }

    public void recordVideo(int frame, int length, boolean picture) {
        window.video(frame, length, picture);
    }

    private long packets() {
        if (!packetsSupported) return -1;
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
        main.postDelayed(tick, 1000);
    }

    void stop() {
        running = false;
        main.removeCallbacks(tick);
        stats = "";
        render();
    }

    private static String percent(int permille) {
        return permille < 0 ? "—" : String.format(Locale.ROOT, "%.1f%%", permille / 10.0);
    }

    private void measure() {
        if (!running) return;
        Sample s = window.finish(SystemClock.elapsedRealtime(), MoonBridge.getEstimatedRttInfo(), packets());
        if (displayStats) {
            String rate = s.kbps < 0 ? "—" : String.format(Locale.ROOT, "%.1f Mbps", s.kbps / 1000.0);
            String timing = s.rtt < 0 ? "—" : s.rtt + (s.jitter < 0 ? "" : " ± " + s.jitter) + " ms";
            // Moonlight's full performance view already shows RTT and frame loss.
            stats = (detailed ? "" : "RTT " + timing + "  ·  丢帧 " + percent(s.frameLoss) + "  ·  ")
                    + (packetsSupported ? "丢包 " + percent(s.packetLoss) + "  ·  " : "") + "视频 " + rate;
            render();
        }
        listener.sample(s.rtt, s.jitter, s.frameLoss, s.kbps, s.packetLoss);
        if (running) main.postDelayed(tick, 1000);
    }

    void setHidden(boolean hidden) {
        this.hidden = hidden;
        render();
    }

    void setMode(int mode) {
        detailed = mode == 2;
        displayStats = mode != 0;
        stats = report = "";
        badge.setVisibility(View.GONE);
        render();
    }

    void setNotice(String text) {
        notice = text == null ? "" : text.trim().replace('\n', ' ');
        render();
    }

    void setPerformanceReport(String text) {
        report = text;
        render();
    }

    private void render() {
        String text = stats;
        if (!notice.isEmpty()) text = text.isEmpty() ? notice : text + "\n" + notice;
        if (detailed) {
            performance.setText(report.isEmpty() ? text : text.isEmpty() ? report : report + "\n" + text);
        } else {
            badge.setText(text);
            badge.setVisibility(hidden || text.isEmpty() ? View.GONE : View.VISIBLE);
            placeBadge();
        }
    }
}
