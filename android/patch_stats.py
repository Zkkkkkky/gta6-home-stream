"""Attach per-session statistics to the staged Moonlight Android 12.2 sources."""


def apply(java, modify):
    renderer = "binding/video/MediaCodecDecoderRenderer.java"
    if not (java / renderer).is_file():
        raise ValueError("Missing staged Moonlight video decoder")
    # Direct rendering and balanced frame pacing submit frames on different threads.
    modify(renderer, [
        ("activeWindowVideoStats.totalFramesRendered++;", "recordRenderedFrame();"),
    ], expected_count=2)
    modify(renderer, [
        ("private PerfOverlayListener perfListener;", """private PerfOverlayListener perfListener;
    private volatile com.limelight.RemoteStats remoteStats;

    public void setRemoteStats(com.limelight.RemoteStats stats) {
        remoteStats = stats;
    }

    private void recordRenderedFrame() {
        activeWindowVideoStats.totalFramesRendered++;
        com.limelight.RemoteStats meter = remoteStats;
        if (meter != null) meter.recordRendered();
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

    private void startRemoteStats() {
        remoteStats = new RemoteStats(homeMetrics != 0, quality != null ? this::onRemoteSample : null,
                controls::setPerformance);
        remoteStats.start();
        decoderRenderer.setRemoteStats(remoteStats);
    }

    private void stopRemoteStats() {
        if (remoteStats != null) {
            decoderRenderer.setRemoteStats(null);
            remoteStats.stop();
            remoteStats = null;
        }
    }"""),
        ("private void stopConnection() {", """private void stopConnection() {
        stopRemoteStats();"""),
        ("super.onDestroy();", """stopRemoteStats();
        super.onDestroy();"""),
    ])
