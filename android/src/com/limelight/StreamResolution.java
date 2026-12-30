package com.limelight;

/** Resolution choices are temporary. Zero leaves Moonlight's saved profile in effect. */
public final class StreamResolution {
    public static final int CHANGE = 4103;

    private StreamResolution() {}

    public static boolean allowed(int height, boolean dataSaver) {
        return switch (height) {
            case 0, 540, 720 -> true;
            case 1080, 1440, 2160 -> !dataSaver;
            default -> false;
        };
    }

    static int width(int height) {
        return height * 16 / 9;
    }

    static int limitBitrate(int configured, int recommended) {
        // Never exceed the user's limit. The saver and network cap apply afterwards.
        int limit = Math.max(1000, recommended);
        return configured > 0 ? Math.min(configured, limit) : limit;
    }
}
