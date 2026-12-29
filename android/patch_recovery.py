"""Remote-only session management for the pinned upstream Game and NvConnection."""


def apply(java, modify):
    conn = (java / "nvstream/NvConnection.java").read_text(encoding="utf-8")
    first = conn.index("                // Acquire the connection semaphore")
    last = conn.index("                // Moonlight-core is not thread-safe", first)
    modify("nvstream/NvConnection.java", [
        ("public class NvConnection {", """public class NvConnection {
    private boolean homeResumeOnly;
    private volatile boolean homeStopped;
    private final Object homeOwner = new Object();
    private boolean homeOwnsCore;
    private volatile NvHTTP homeClient;
    public void cancelPendingStart() {
        homeStopped = true;
        NvHTTP client = homeClient;
        if (client != null) client.cancelHomeCalls();
    }
    public void requireExistingGame() { homeResumeOnly = true; }"""),
        (conn[first:last], ""),
        ("context.connListener = connectionListener;", """// Serialize the HTTP request too: /resume must not race the last stop.
                if (homeStopped) return;
                try {
                    connectionAllowed.acquire();
                } catch (InterruptedException interrupted) {
                    Thread.currentThread().interrupt();
                    if (!homeStopped) connectionListener.stageFailed(context.streamConfig.getApp().getAppName(), 0, 0);
                    return;
                }
                try {
                    if (!homeStopped) startExclusive();
                } finally {
                    homeClient = null;
                    if (!started) connectionAllowed.release();
                }
            }

            private boolean started;
            private void startExclusive() {
                context.connListener = connectionListener;"""),
        ("String serverInfo = h.getServerInfo(true);", """homeClient = h;
        if (homeStopped) return false;
        String serverInfo = h.getServerInfo(true);"""),
        ("if (!startApp()) {", """if (!startApp()) {
                        if (homeStopped) return;"""),
        ("} catch (XmlPullParserException | IOException e) {", """} catch (XmlPullParserException | IOException e) {
                    if (homeStopped) return;"""),
        ("if (!h.launchApp(context, \"resume\",", """if (homeStopped) return false;
                    if (!h.launchApp(context, "resume","""),
        ("if (!h.launchApp(context, \"launch\",", """if (homeStopped) return false;
        if (!h.launchApp(context, "launch","""),
        ("// Interrupt any pending connection. This is thread-safe.\n        MoonBridge.interruptConnection();",
         """cancelPendingStart();
        // Never interrupt a different (possibly newly resumed) native session.
        synchronized (homeOwner) {
            if (!homeOwnsCore) return;
            MoonBridge.interruptConnection();
        }"""),
        ("MoonBridge.stopConnection();", """synchronized (homeOwner) {
                if (!homeOwnsCore) return;
                homeOwnsCore = false;
            }
            MoonBridge.stopConnection();"""),
        ("MoonBridge.setupBridge(videoDecoderRenderer, audioRenderer, connectionListener);",
         """synchronized (homeOwner) {
                        if (homeStopped) return;
                        homeOwnsCore = true;
                    }
                    MoonBridge.setupBridge(videoDecoderRenderer, audioRenderer, connectionListener);"""),
        ("""// semaphore count for them.
                        connectionAllowed.release();
                        return;
                    }""", """// semaphore count for them in run()'s finally block.
                        synchronized (homeOwner) { homeOwnsCore = false; }
                        MoonBridge.cleanupBridge();
                        return;
                    }
                    started = true; // stop() now owns the single release."""),
        ("// If there's a game running, resume it", """// Never turn an automatic recovery into a fresh launch. Check again after
        // the authenticated lookup, since the game could have ended in the interim.
        if (homeResumeOnly && h.getCurrentGame(serverInfo) != app.getAppId()) {
            context.connListener.displayMessage("原会话已结束，请返回首页手动启动。");
            return false;
        }
        // If there's a game running, resume it"""),
    ])
    modify("Game.java", [
        ("private boolean connected = false;", """private boolean connected = false;
    private boolean homeForeground;
    private long remoteStarted;
    private RemoteQuality quality;

    private boolean canRecover() {
        return quality != null && homeForeground && !isFinishing() && !isDestroyed()
                && !displayedFailureDialog && !isInPictureInPictureMode();
    }

    private void onRemoteSample(int rtt, int jitter, int frames, int kbps, int packets) {
        if (!connected || !canRecover()) return;
        long now = android.os.SystemClock.elapsedRealtime();
        int lower = quality.sample(now, rtt, jitter, frames, kbps, packets);
        boolean allowed = now >= getIntent().getLongExtra("remoteAllowChangeAt", 0);
        if (lower > 0 && allowed && now - remoteStarted >= 10000) {
            returnToHost(RemoteRecovery.ADAPT, lower);
        } else {
            showRemoteNotice(!quality.warning() ? "" : allowed && quality.bitrate() > 2000
                    ? "网络持续拥堵时将降码率并接回游戏" : "网络拥堵");
        }
    }

    private void returnToHost(int reason, int nextKbps) {
        displayedFailureDialog = true;
        long played = remoteStarted == 0 ? 0 : android.os.SystemClock.elapsedRealtime() - remoteStarted;
        setResult(reason, new android.content.Intent().putExtra("remoteCap", nextKbps)
                .putExtra("remotePlayed", played));
        // Stop only this transport. Do not tell Sunshine to quit the running game.
        stopConnection();
        finish();
    }"""),
        ("tombstonePrefs = Game.this", """if (remoteStream) {
            boolean adaptive = getIntent().getBooleanExtra("remoteAdaptive", true);
            quality = new RemoteQuality(prefConfig.bitrate, getIntent().getIntExtra("remoteCap", 0), adaptive);
            prefConfig.bitrate = quality.bitrate();
            if (adaptive) prefConfig.framePacing = PreferenceConfiguration.FRAME_PACING_MIN_LATENCY;
        }
        tombstonePrefs = Game.this"""),
        ("controllerHandler = new ControllerHandler(this, conn, this, prefConfig);",
         """if (savedInstanceState != null || getIntent().getBooleanExtra("homeResumeOnly", false))
            conn.requireExistingGame();
        controllerHandler = new ControllerHandler(this, conn, this, prefConfig);"""),
        ("setResult(android.app.Activity.RESULT_CANCELED);", """homeForeground = true;
        setResult(android.app.Activity.RESULT_CANCELED);"""),
        ("protected void onPause() {", """protected void onPause() {
        homeForeground = false;"""),
        ("attemptedConnection = true;", """attemptedConnection = true;
            connecting = true;"""),
        ("if (connecting || connected) {", """if (connecting || connected) {
            conn.cancelPendingStart();"""),
        ("if (connected && !isFinishing()) setResult(android.app.Activity.RESULT_OK);",
         """homeForeground = false;
        if (connected && !isFinishing()) setResult(android.app.Activity.RESULT_OK);"""),
        ("connected = true;", """if (isFinishing() || isDestroyed() || displayedFailureDialog || !connecting) return;
                connected = true;
                remoteStarted = android.os.SystemClock.elapsedRealtime();"""),
        ("setInputGrabState(true);", """if (connected && !isFinishing() && !isDestroyed()) setInputGrabState(true);"""),
        ("// A reconnect can race the previous RTSP teardown.", """// A remote RTSP failure follows a successful /launch or /resume.
        // A later attempt may only resume that game. Other startup errors stay visible.
        if (quality != null && stage != null && stage.toUpperCase(java.util.Locale.ROOT).contains("RTSP")
                && errorCode == -1) {
            runOnUiThread(() -> {
                if (!canRecover()) { if (!isFinishing()) finish(); return; }
                // The failed native startup owns cleanup and releases its semaphore.
                connecting = false;
                returnToHost(RemoteRecovery.LOST, quality.bitrate());
            });
            return;
        }
        // A reconnect can race the previous RTSP teardown."""),
        ("// Let the display go to sleep now", """if (connected && canRecover() && RemoteRecovery.isNetworkLoss(errorCode)) {
                    setInputGrabState(false);
                    returnToHost(RemoteRecovery.LOST, quality.nextBitrate());
                    return;
                }
                // Let the display go to sleep now"""),
    ])
