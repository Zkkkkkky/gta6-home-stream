"""GTA6 Home 2.1. Apply only to a staged Moonlight Android v12.2 source tree."""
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
    path.write_text("// Modified for GTA6 Home 2.1 (2026-12-29)\n" + code, encoding="utf-8")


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
    private volatile okhttp3.Call pairingCall;

    public void cancelHomeCalls() {
        homeCanceled = true;
        okhttp3.Call call = pairingCall;
        if (call != null) call.cancel();
        httpClientLongConnectTimeout.dispatcher().cancelAll();
    }
    """),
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
        if (pairing) {
            // Cancellation can race the gap between two calls on the dispatcher.
            pairingCall = call;
            if (homeCanceled || Thread.currentThread().isInterrupted()) call.cancel();
        }
        Response response = call.execute();"""),
])
# Preserve every handshake check and failure return. A failed or competing attempt
# must not revoke a pairing or mask the original error with a second request.
modify("nvstream/http/PairingManager.java", [
    ("            http.unpair();\n", ""),
], expected_count=7)
modify("nvstream/NvConnection.java", [
    ("return quitAndLaunch(h, context);", """context.connListener.displayMessage("电脑正在串流其他应用，请先在电脑端确认。");
                    return false;"""),
])
game = (java / "Game.java").read_text(encoding="utf-8")
start = game.index("        // Report this shortcut being used")
end = game.index("\n    }", start)
changes = [(game[start:end], "        // This client has a single local launcher. No dynamic shortcuts.")]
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
modify("utils/Dialog.java", [
    ("HelpLauncher.launchTroubleshooting(activity);",
     'android.widget.Toast.makeText(activity.getApplicationContext(), '
     '"请检查家庭 Wi-Fi 和电脑上的 GTA6 家庭串流服务，然后重试。", android.widget.Toast.LENGTH_LONG).show();'),
])
modify("preferences/StreamSettings.java", [
    ("new Intent(this, PcView.class)", "new Intent(this, cn.home.streamgateway.MainActivity.class)"),
])
