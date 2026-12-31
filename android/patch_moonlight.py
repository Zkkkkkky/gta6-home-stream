"""GTA6 Home. Apply only to a staged Moonlight Android v12.2 source tree."""
import sys
from pathlib import Path

base = Path(sys.argv[1]).resolve()
if not base.is_relative_to(Path(__file__).resolve().parents[1] / "runtime") or "upstream" in base.parts:
    raise SystemExit("Refusing to patch anything except the build directory")
java = base / "com/limelight"


def modify(file, changes, expected_count=1):
    path = java / file
    code = path.read_text(encoding="utf-8")
    for before, after in changes:
        if code.count(before) != expected_count:
            raise ValueError(f"Unexpected upstream source in {file}: {before[:60]}")
        code = code.replace(before, after)
    path.write_text("// Modified for GTA6 Home (2026-12-29)\n" + code, encoding="utf-8")


modify("nvstream/http/NvHTTP.java", [
    (".proxy(Proxy.NO_PROXY)", ".proxy(Proxy.NO_PROXY).followRedirects(false).followSslRedirects(false)"),
    # Keep the existing timeout on launch, resume and quit. Only getservercert waits for a PIN.
    (".readTimeout(0, TimeUnit.MILLISECONDS)", ".readTimeout(120000, TimeUnit.MILLISECONDS)"),
    ("return openHttpConnectionToString(enableReadTimeout ? httpClientLongConnectTimeout : httpClientLongConnectNoReadTimeout,",
     """OkHttpClient phaseClient = enableReadTimeout ? httpClientLongConnectTimeout :
                httpClientLongConnectTimeout.newBuilder().readTimeout(HOME_PIN_WAIT_MS, TimeUnit.MILLISECONDS).build();
        return openHttpConnectionToString(phaseClient,"""),
    ("public class NvHTTP {", """public class NvHTTP {
    public static final int HOME_PIN_WAIT_MS = 240_000;
    private volatile boolean homeCanceled;
    private volatile okhttp3.Call homeCall;
    private android.content.Context homeContext;
    public final com.limelight.RemoteProgress homeProgress = new com.limelight.RemoteProgress();

    public NvHTTP withHomeContext(android.content.Context context) {
        homeContext = context.getApplicationContext();
        return this;
    }

    private boolean isRemoteHost() {
        return com.limelight.HomeStream.isRemoteAddress(baseUrlHttp.host());
    }

    public void cancelHomeCalls() {
        homeCanceled = true;
        okhttp3.Call call = homeCall;
        if (call != null) call.cancel();
        httpClientLongConnectTimeout.dispatcher().cancelAll();
    }
    """),
    # Upstream permits CA-issued certificates and plaintext discovery after a 401.
    # Only the LAN pairing path may use those fallbacks.
    ("public void checkServerTrusted(X509Certificate[] certs, String authType) throws CertificateException {",
     """public void checkServerTrusted(X509Certificate[] certs, String authType) throws CertificateException {
                if (isRemoteHost()) {
                    if (serverCert == null || certs == null || certs.length != 1 || !serverCert.equals(certs[0]))
                        throw new CertificateException("Remote host certificate mismatch");
                    return;
                }"""),
    ("return HttpsURLConnection.getDefaultHostnameVerifier().verify(hostname, session);",
     "return !isRemoteHost() && HttpsURLConnection.getDefaultHostnameVerifier().verify(hostname, session);"),
    ("if (e.getErrorCode() == 401) {", "if (!isRemoteHost() && e.getErrorCode() == 401) {"),
    ("HttpUrl completeUrl = getCompleteUrl(baseUrl, path, query);",
     """if (isRemoteHost()) {
            if (serverCert == null || !baseUrl.isHttps() || baseUrl.port() != DEFAULT_HTTPS_PORT
                    || !baseUrl.host().equals(baseUrlHttp.host())
                    || !("serverinfo".equals(path) || "applist".equals(path)
                         || "launch".equals(path) || "resume".equals(path))) {
                throw new IOException("异地连接仅允许已配对电脑的加密串流。");
            }
            android.net.Network vpn = com.limelight.RemoteNetwork.requireRoute(homeContext, baseUrl.host());
            // Both paths are confined to the same verified VPN. Never fall back to
            // arbitrary cellular sockets, an HTTP proxy, or unpaired discovery.
            javax.net.SocketFactory factory = homeProgress.begin(baseUrl.host(), path)
                    ? com.limelight.RemoteSockets.systemRoute(homeContext, vpn, baseUrl.host())
                    : vpn.getSocketFactory();
            client = client.newBuilder().socketFactory(factory).eventListener(homeProgress)
                    .connectTimeout(6, TimeUnit.SECONDS).retryOnConnectionFailure(false).build();
        }
        HttpUrl completeUrl = getCompleteUrl(baseUrl, path, query);"""),
    ("Response response = performAndroidTlsHack(client).newCall(request).execute();",
     """boolean pairing = "pair".equals(path);
        // Each pairing GET changes the handshake state. Never retry it as a normal GET.
        if (pairing) {
            client = client.newBuilder().retryOnConnectionFailure(false)
                    .addNetworkInterceptor(chain -> {
                        Response reply = chain.proceed(chain.request());
                        // OkHttp can otherwise replay a GET on 503 with Retry-After: 0.
                        if (!reply.isSuccessful()) {
                            reply.close();
                            throw new HostHttpResponseException(reply.code(), reply.message());
                        }
                        return reply;
                    }).build();
        }
        okhttp3.Call call = performAndroidTlsHack(client).newCall(request);
        // Close the gap between preparing and dispatching /launch or /resume too.
        homeCall = call;
        if (homeCanceled || Thread.currentThread().isInterrupted()) call.cancel();
        Response response = call.execute();"""),
])
# Preserve every handshake check and failure return. A failed or competing attempt
# must not revoke a pairing or mask the original error with a second request.
modify("nvstream/http/PairingManager.java", [
    ("            http.unpair();\n", ""),
], expected_count=7)
modify("nvstream/NvConnection.java", [
    ("new NvHTTP(context.serverAddress, context.httpsPort, uniqueId, context.serverCert, cryptoProvider);",
     "new NvHTTP(context.serverAddress, context.httpsPort, uniqueId, context.serverCert, cryptoProvider).withHomeContext(appContext);"),
    ("ComputerDetails details = h.getComputerDetails(serverInfo);",
     """ComputerDetails details = h.getComputerDetails(serverInfo);
        if (com.limelight.HomeStream.isRemoteAddress(context.serverAddress.address)
                && !com.limelight.HomeStream.isTrustedRemoteHost(appContext, details, context.serverCert)) {
            throw new IOException("无法确认已配对的家中电脑，已停止异地连接。");
        }"""),
    # Native code consumes sessionUrl0 for the port and the encrypted RTSP flag.
    # Verify both, and re-check UDP routing after any wait for the previous stream.
    ("MoonBridge.setupBridge(videoDecoderRenderer, audioRenderer, connectionListener);",
     """if (com.limelight.HomeStream.isRemoteAddress(context.serverAddress.address)) {
                        try {
                            if (!("rtspenc://" + context.serverAddress.address + ":48010").equals(context.rtspSessionUrl))
                                throw new IOException("电脑未提供预期的加密串流地址。");
                            com.limelight.RemoteNetwork.requireRoute(appContext, context.serverAddress.address);
                        } catch (IOException e) {
                            context.connListener.displayMessage(e.getMessage());
                            context.connListener.stageFailed(appName, 0, 0);
                            return;
                        }
                    }
                    MoonBridge.setupBridge(videoDecoderRenderer, audioRenderer, connectionListener);"""),
    ("return quitAndLaunch(h, context);", """context.connListener.displayMessage("电脑正在串流其他应用，请先在电脑端确认。");
                    return false;"""),
])
game = (java / "Game.java").read_text(encoding="utf-8")
start = game.index("        // Report this shortcut being used")
end = game.index("\n    }", start)
changes = [(game[start:end], "        // This client has a single local launcher. No dynamic shortcuts.")]
# readPreferences creates a fresh object for each Game. Apply caps before display,
# decoder and refresh-rate selection. Never persist this session's quality settings.
changes.extend([
    ("prefConfig = PreferenceConfiguration.readPreferences(this);",
     """prefConfig = PreferenceConfiguration.readPreferences(this);
        final boolean remoteStream = HomeStream.isRemoteAddress(getIntent().getStringExtra(EXTRA_HOST));
        if (remoteStream && getIntent().getBooleanExtra("remoteDataSaver", false)) {
            if (prefConfig.width > 1280 || prefConfig.height > 720) {
                double scale = Math.min(1280.0 / prefConfig.width, 720.0 / prefConfig.height);
                prefConfig.width = (int)(prefConfig.width * scale) & ~1;
                prefConfig.height = (int)(prefConfig.height * scale) & ~1;
            }
            prefConfig.fps = Math.min(prefConfig.fps, 60);
            prefConfig.bitrate = Math.min(prefConfig.bitrate, 8000);
        }"""),
    (".setMaxPacketSize(1392)", ".setMaxPacketSize(remoteStream ? 1024 : 1392)"),
    (".setRemoteConfiguration(StreamConfiguration.STREAM_CFG_AUTO) // NvConnection will perform LAN and VPN detection",
     ".setRemoteConfiguration(remoteStream ? StreamConfiguration.STREAM_CFG_REMOTE : StreamConfiguration.STREAM_CFG_AUTO)"),
])
# A user switching apps can resume the game from Recents. Back still returns to settings.
changes.append(("    public void onUserLeaveHint() {", """    protected void onResume() {
        super.onResume();
        setResult(android.app.Activity.RESULT_CANCELED);
    }

    @Override
    public void onUserLeaveHint() {
        if (connected && !isFinishing()) setResult(android.app.Activity.RESULT_OK);"""))
failed = "public void stageFailed(final String stage, final int portFlags, final int errorCode) {"
changes.append((failed, failed + """
        // A reconnect can race the previous RTSP teardown. Allow one delayed retry.
        if (stage != null && stage.toUpperCase(java.util.Locale.ROOT).contains("RTSP")
                && errorCode == -1 && getIntent().getBooleanExtra("homeRetry", false)) {
            runOnUiThread(() -> {
                if (isFinishing() || displayedFailureDialog) return;
                displayedFailureDialog = true;
                setResult(android.app.Activity.RESULT_FIRST_USER);
                finish();
            });
            return;
        }"""))
for space in ("", " "):
    changes.append(("MoonBridge.testClientConnectivity(ServerHelper.CONNECTION_TEST_SERVER,"
                    + space + "443, portFlags)", "MoonBridge.ML_TEST_RESULT_INCONCLUSIVE"))
modify("Game.java", changes)
import patch_stats
import patch_recovery
patch_stats.apply(java, modify)
patch_recovery.apply(java, modify)
import patch_panel
import patch_resolution
import patch_triggers
patch_panel.apply(java, modify)
patch_resolution.apply(java, modify)
patch_triggers.apply(java, modify)
modify("utils/Dialog.java", [
    ("HelpLauncher.launchTroubleshooting(activity);",
     """boolean remote = activity instanceof com.limelight.Game && com.limelight.HomeStream.isRemoteAddress(
                        activity.getIntent().getStringExtra(com.limelight.Game.EXTRA_HOST));
                android.widget.Toast.makeText(activity.getApplicationContext(), remote
                        ? "请检查两端的 Tailscale 连接和电脑端异地串流授权，然后重试。"
                        : "请检查家庭 Wi-Fi 和电脑上的 GTA6 家庭串流服务，然后重试。", android.widget.Toast.LENGTH_LONG).show();"""),
])
modify("preferences/StreamSettings.java", [
    ("new Intent(this, PcView.class)", "new Intent(this, cn.home.streamgateway.MainActivity.class)"),
    # Add the host's 40 x 2 cadence before Moonlight checks for a duplicate native rate.
    ("if (!PreferenceConfiguration.readPreferences(this.getActivity()).unlockFps) {",
     """boolean unlockFps = PreferenceConfiguration.readPreferences(this.getActivity()).unlockFps;
            ListPreference rates = (ListPreference) findPreference(PreferenceConfiguration.FPS_PREF_STRING);
            if (unlockFps || Math.round(maxSupportedFps) >= 80) {
                if (rates.findIndexOfValue("80") < 0) {
                    int index = rates.findIndexOfValue("60") + 1;
                    var labels = new java.util.ArrayList<>(Arrays.asList(rates.getEntries()));
                    var values = new java.util.ArrayList<>(Arrays.asList(rates.getEntryValues()));
                    labels.add(index, "80 " + getResources().getString(R.string.fps_suffix_fps));
                    values.add(index, "80");
                    rates.setEntries(labels.toArray(new CharSequence[0]));
                    rates.setEntryValues(values.toArray(new CharSequence[0]));
                }
            } else if ("80".equals(rates.getValue())) {
                // Unlock was disabled on a slower display. Restore a selectable rate and its bitrate.
                setValue(PreferenceConfiguration.FPS_PREF_STRING, "60");
                resetBitrateToDefault(PreferenceManager.getDefaultSharedPreferences(getActivity()), null, null);
            }
            if (!unlockFps) {"""),
])
import patch_gamepad
patch_gamepad.apply(java, modify)
