"""Attach the in-game controller to the staged Game view, never another Activity."""


def apply(java, modify):
    modify("binding/video/MediaCodecDecoderRenderer.java", [
        ("private PerfOverlayListener perfListener;", """private PerfOverlayListener perfListener;
    private volatile boolean detailEnabled;
    public void setDetailEnabled(boolean enabled) { detailEnabled = enabled; }"""),
        ("this.prefs = prefs;", """this.prefs = prefs;
        detailEnabled = prefs.enablePerfOverlay;"""),
        ("if (prefs.enablePerfOverlay) {", "if (detailEnabled) {"),
    ])
    modify("Game.java", [
        ("private boolean homeForeground;", """private boolean homeForeground;
    private GameControls controls;
    private int homeMetrics;
    private boolean restoreGrab, quitRequested;
    private final android.os.Handler controlsHandler = new android.os.Handler(android.os.Looper.getMainLooper());

    private boolean controlsActive() {
        return connected && homeForeground && !isDestroyed() && !isFinishing()
                && !displayedFailureDialog && !isHidingOverlays && !isInPictureInPictureMode();
    }

    private void attachControls() {
        if (controls != null) return;
        performanceOverlayView.setTextSize(11);
        controls = new GameControls((FrameLayout) streamView.getParent(), new GameControls.Host() {
            public void metrics(int mode) {
                if (!controlsActive()) return;
                homeMetrics = mode;
                prefConfig.enablePerfOverlay = mode == 2;
                decoderRenderer.setDetailEnabled(mode == 2);
                performanceOverlayView.setText("");
                performanceOverlayView.setVisibility(mode == 2 ? View.VISIBLE : View.GONE);
                if (remoteStats != null) remoteStats.setMode(mode);
            }
            public boolean supports(int height) { return supportsStreamResolution(height); }
            public void change(int height) {
                if (!quitRequested && controlsActive()) changeStreamResolution(height);
            }
            public void quit() { requestGameExit(); }
            public void expanded(boolean open) {
                if (open) {
                    restoreGrab = grabbedInput;
                    if (restoreGrab) setInputGrabState(false);
                } else {
                    restorePanelInput();
                }
            }
        }, quality != null, resolutionSaver, homeMetrics, currentStreamResolution(),
                prefConfig.width, prefConfig.height);
        controls.hideForPip(isHidingOverlays);
    }

    private void restorePanelInput() {
        if (restoreGrab && controlsActive()) {
            restoreGrab = false;
            setInputGrabState(true);
        }
    }

    // Only the second, explicit confirmation calls this. Keep streaming while
    // Windows asks the tracked game to close so the player can answer a save prompt.
    private void requestGameExit() {
        if (quitRequested || !controlsActive()) return;
        quitRequested = true;
        sendExitKey((short) 0x8086); // F23
        controlsHandler.postDelayed(() -> {
            if (!quitRequested || !controlsActive()) {
                quitRequested = false;
                return;
            }
            sendExitKey((short) 0x8087); // F24
            Toast.makeText(this, "已发送退出请求。如游戏提示，请继续确认。", Toast.LENGTH_SHORT).show();
            controlsHandler.postDelayed(() -> {
                quitRequested = false;
                if (controlsActive()) Toast.makeText(this,
                        "游戏仍在运行。请检查游戏提示或让游戏窗口回到前台后重试。", Toast.LENGTH_LONG).show();
            }, 12000);
        }, 100);
    }

    private void sendExitKey(short key) {
        conn.sendKeyboardInput(key, KeyboardPacket.KEY_DOWN, (byte)0, (byte)0);
        conn.sendKeyboardInput(key, KeyboardPacket.KEY_UP, (byte)0, (byte)0);
    }

    private void detachControls() {
        controlsHandler.removeCallbacksAndMessages(null);
        if (controls != null) {
            restoreGrab = false;
            controls.close();
            ((FrameLayout) streamView.getParent()).removeView(controls);
            controls = null;
        }
    }

    @Override public boolean dispatchTouchEvent(MotionEvent e) {
        if (controls != null) controls.observe(e);
        return super.dispatchTouchEvent(e);
    }

    @Override public void onBackPressed() {
        if (controls == null || !controls.back()) super.onBackPressed();
    }"""),
        ("// Check if the user has enabled performance stats overlay", """// This Game owns a fresh preference snapshot. Leave saved settings untouched.
        int requestedMetrics = getIntent().getIntExtra("homeMetrics", -1);
        homeMetrics = requestedMetrics >= 0 && requestedMetrics <= 2 ? requestedMetrics
                : prefConfig.enablePerfOverlay ? 2 : remoteStream && getIntent().getBooleanExtra("remoteStats", true) ? 1 : 0;
        prefConfig.enablePerfOverlay = homeMetrics == 2;"""),
        ('notificationOverlayView, getIntent().getBooleanExtra("remoteStats", true), this::onRemoteSample);',
         'notificationOverlayView, homeMetrics != 0, this::onRemoteSample);'),
        ('new android.content.Intent().putExtra("remoteCap", nextKbps)',
         'new android.content.Intent().putExtra("homeMetrics", homeMetrics).putExtra("remoteCap", nextKbps)'),
        ("remoteStarted = android.os.SystemClock.elapsedRealtime();",
         """remoteStarted = android.os.SystemClock.elapsedRealtime();
                attachControls();"""),
        ("if (connected && !isFinishing() && !isDestroyed()) setInputGrabState(true);",
         """if (controlsActive() && (controls == null || !controls.isOpen())) setInputGrabState(true);"""),
        ("homeForeground = false;\n        if (isFinishing()) {",
         """homeForeground = false;
        if (controls != null) controls.close();
        if (isFinishing()) {"""),
        ("homeForeground = true;", """homeForeground = true;
        restorePanelInput();"""),
        ("isHidingOverlays = true;", """isHidingOverlays = true;
                if (controls != null) controls.hideForPip(true);"""),
        ("isHidingOverlays = false;", """isHidingOverlays = false;
                if (controls != null) controls.hideForPip(false);
                restorePanelInput();"""),
        ("private void stopConnection() {", """private void stopConnection() {
        detachControls();"""),
        ("super.onDestroy();", """detachControls();
        super.onDestroy();"""),
        ("if (remoteStats != null) remoteStats.setPerformanceReport(text);",
         """if (!connected || homeMetrics != 2) return;
                if (remoteStats != null) remoteStats.setPerformanceReport(text);"""),
        ("if (!connected || !canRecover()) return;",
         "if (!connected || !canRecover() || quitRequested) return;"),
        ("if (lower > 0 && allowed && now - remoteStarted >= 10000)",
         "if (lower > 0 && allowed && now - remoteStarted >= 10000 && (controls == null || !controls.isOpen()))"),
        ("if (connected && canRecover() && RemoteRecovery.isNetworkLoss(errorCode)) {",
         """if (quitRequested && connected) {
                    displayedFailureDialog = true;
                    controllerHandler.stop();
                    setInputGrabState(false);
                    stopConnection();
                    setResult(android.app.Activity.RESULT_CANCELED);
                    finish();
                    return;
                }
                if (connected && canRecover() && RemoteRecovery.isNetworkLoss(errorCode)) {"""),
    ])
