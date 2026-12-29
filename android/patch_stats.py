"""Attach per-session statistics to the staged Moonlight Android 12.2 sources."""


def apply(java, modify):
    renderer = "binding/video/MediaCodecDecoderRenderer.java"
    if not (java / renderer).is_file():
        raise ValueError("Missing staged Moonlight video decoder")
    modify(renderer, [
        ("private PerfOverlayListener perfListener;", """private PerfOverlayListener perfListener;
    private volatile com.limelight.RemoteStats remoteStats;

    public void setRemoteStats(com.limelight.RemoteStats stats) {
        remoteStats = stats;
    }"""),
        ("if (lastFrameNumber == 0) {", """com.limelight.RemoteStats meter = remoteStats;
        if (meter != null) {
            meter.recordVideo(frameNumber, decodeUnitLength, decodeUnitType == MoonBridge.BUFFER_TYPE_PICDATA);
        }

        if (lastFrameNumber == 0) {"""),
    ])
    modify("Game.java", [
        ("private TextView performanceOverlayView;", """private TextView performanceOverlayView;
    private RemoteStats remoteStats;

    private void showRemoteNotice(String text) {
        if (remoteStats != null) remoteStats.setNotice(text);
    }

    private void stopRemoteStats() {
        if (remoteStats != null) {
            decoderRenderer.setRemoteStats(null);
            remoteStats.stop();
        }
    }"""),
        ("// Don't stream HDR if the decoder can't support it",
         """if (HomeStream.isRemoteAddress(getIntent().getStringExtra(EXTRA_HOST))) {
            remoteStats = new RemoteStats((FrameLayout) streamView.getParent(), performanceOverlayView,
                    notificationOverlayView, getIntent().getBooleanExtra("remoteStats", true), this::onRemoteSample);
        }

        // Don't stream HDR if the decoder can't support it"""),
        ("connected = true;", """connected = true;
                if (remoteStats != null && !isFinishing() && !isDestroyed()) {
                    remoteStats.start();
                    decoderRenderer.setRemoteStats(remoteStats);
                }"""),
        ("private void stopConnection() {", """private void stopConnection() {
        stopRemoteStats();"""),
        ("super.onDestroy();", """stopRemoteStats();
        remoteStats = null;
        super.onDestroy();"""),
        ("isHidingOverlays = true;", """isHidingOverlays = true;
                if (remoteStats != null) remoteStats.setHidden(true);"""),
        ("isHidingOverlays = false;", """isHidingOverlays = false;
                if (remoteStats != null) remoteStats.setHidden(false);"""),
        ("performanceOverlayView.setText(text);", """if (remoteStats != null) remoteStats.setPerformanceReport(text);
                else performanceOverlayView.setText(text);"""),
    ])
