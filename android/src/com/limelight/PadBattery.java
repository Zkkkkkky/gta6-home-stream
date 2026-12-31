package com.limelight;

/** One reading from a physical DualSense. A missing reading is not an empty battery. */
public final class PadBattery {
    public static final PadBattery UNKNOWN = new PadBattery(-1, false);
    public final int percent;
    public final String percentage;
    public final boolean charging;

    private PadBattery(int percent, boolean charging) {
        this.percent = percent;
        this.percentage = percent < 0 ? "" : percent + "%";
        this.charging = charging;
    }

    public static PadBattery from(float capacity, boolean charging) {
        int percent = capacity >= 0f && capacity <= 1f ? Math.round(100f * capacity) : -1;
        return new PadBattery(percent, charging);
    }

    public boolean low() {
        return !charging && percent >= 0 && percent <= 20;
    }

    String label() {
        return "PS5 " + (percent < 0 ? "电量未知" : percentage) + (charging ? " · 充电中" : "");
    }
}
