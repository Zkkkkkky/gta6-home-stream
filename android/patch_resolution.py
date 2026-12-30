"""Session-only resolution choices for the staged Moonlight Android 12.2 client."""


def apply(java, modify):
    # Use the codec that actually negotiated this session. The active decoder's
    # capabilities are more useful than a device-wide list including unused codecs.
    modify("binding/video/MediaCodecDecoderRenderer.java", [
        ("public int getActiveVideoFormat() {", """public boolean supportsSessionSize(int width, int height, int fps) {
        if (initialWidth == width && initialHeight == height) return true;
        MediaCodecInfo codec;
        String mime;
        if ((videoFormat & MoonBridge.VIDEO_FORMAT_MASK_H264) != 0) {
            codec = avcDecoder;
            mime = "video/avc";
        } else if ((videoFormat & MoonBridge.VIDEO_FORMAT_MASK_H265) != 0) {
            codec = hevcDecoder;
            mime = "video/hevc";
        } else if ((videoFormat & MoonBridge.VIDEO_FORMAT_MASK_AV1) != 0) {
            codec = av1Decoder;
            mime = "video/av01";
        } else return false;
        try {
            if (codec == null || !codec.isHardwareAccelerated()) return false;
            MediaCodecInfo.VideoCapabilities caps = codec.getCapabilitiesForType(mime).getVideoCapabilities();
            if (caps == null || !caps.areSizeAndRateSupported(width, height, fps)) return false;
            // Some drivers publish no performance points. The current session has
            // already demonstrated this frame rate at the larger size.
            if (width <= initialWidth && height <= initialHeight && fps <= refreshRate) return true;
            PreferenceConfiguration probe = new PreferenceConfiguration();
            probe.width = width;
            probe.height = height;
            probe.fps = fps;
            return decoderCanMeetPerformancePoint(caps, probe);
        } catch (RuntimeException invalidCapabilities) {
            return false;
        }
    }

    public int getActiveVideoFormat() {"""),
    ])
    selector = 'final boolean remoteStream = HomeStream.isRemoteAddress(getIntent().getStringExtra(EXTRA_HOST));'
    modify("Game.java", [
        ("private boolean homeForeground;", """private boolean homeForeground;
    private int homeResolution;
    private boolean resolutionSaver;

    public int currentStreamResolution() {
        return homeResolution;
    }

    public boolean supportsStreamResolution(int height) {
        if (!StreamResolution.allowed(height, resolutionSaver)) return false;
        if (height == 0) return true;
        if (height == 2160 && !getIntent().getBooleanExtra("homeSupports4K", false)) return false;
        return decoderRenderer != null && decoderRenderer.supportsSessionSize(
                StreamResolution.width(height), height, prefConfig.fps);
    }

    public void changeStreamResolution(int height) {
        if (!connected || !homeForeground || isFinishing() || isDestroyed() || displayedFailureDialog
                || isInPictureInPictureMode() || height == homeResolution || !supportsStreamResolution(height)) return;
        homeResolution = height;
        returnToHost(StreamResolution.CHANGE, prefConfig.bitrate);
    }"""),
        ('.putExtra("remoteCap", nextKbps)', '''.putExtra("remoteCap", nextKbps)
                .putExtra("homeResolution", homeResolution)'''),
        # Preferences are a fresh snapshot. Set the size before display selection,
        # data saver and adaptation so neither existing bitrate ceiling is bypassed.
        (selector, selector + """
        resolutionSaver = remoteStream && getIntent().getBooleanExtra("remoteDataSaver", false);
        int selectedHeight = getIntent().getIntExtra("homeResolution", 0);
        if (StreamResolution.allowed(selectedHeight, resolutionSaver) && selectedHeight > 0
                && (selectedHeight != 2160 || getIntent().getBooleanExtra("homeSupports4K", false))) {
            homeResolution = selectedHeight;
            prefConfig.width = StreamResolution.width(selectedHeight);
            prefConfig.height = selectedHeight;
            int targetFps = resolutionSaver ? Math.min(prefConfig.fps, 60) : prefConfig.fps;
            int recommended = PreferenceConfiguration.getDefaultBitrate(
                    prefConfig.width + "x" + selectedHeight, Integer.toString(targetFps));
            prefConfig.bitrate = StreamResolution.limitBitrate(prefConfig.bitrate, recommended);
        }"""),
    ])
