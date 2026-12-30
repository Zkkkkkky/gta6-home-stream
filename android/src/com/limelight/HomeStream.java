package com.limelight;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Base64;

import com.limelight.binding.PlatformBinding;
import com.limelight.computers.IdentityManager;
import com.limelight.nvstream.http.ComputerDetails;
import com.limelight.nvstream.http.HostHttpResponseException;
import com.limelight.nvstream.http.LimelightCryptoProvider;
import com.limelight.nvstream.http.NvApp;
import com.limelight.nvstream.http.NvHTTP;
import com.limelight.nvstream.http.PairingManager;
import com.limelight.nvstream.http.PairingManager.PairState;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.net.SocketTimeoutException;
import java.security.cert.CertificateException;
import java.security.cert.CertificateFactory;
import java.security.cert.X509Certificate;

import javax.net.ssl.SSLException;

/** Pair on the home LAN only. A Tailscale address may reach that same trusted host. */
public final class HomeStream {
    private static final String HOST = "GTA6 Home";
    private static final String GAME = "GTA6";
    private static final int TLS_PORT = 47984;
    private static final String TRUST = "home_stream_host";
    private static final String REMOTE_PAIR = "请先在家庭 Wi-Fi 下与这台电脑配对，再使用异地串流。";
    private static final String REMOTE_MISMATCH = "无法确认这是已配对的家中电脑。请核对 Tailscale 地址和电脑端授权。";
    private static final String PENDING = "电脑还有一条配对请求。请等电脑端旧请求消失后，再连接获取新码。";
    private final Context context;
    private final SharedPreferences trust;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Listener listener;
    private volatile Attempt current;

    public interface Listener {
        void onStatus(String text);
        void onPin(String pin);
        void onReady(Intent game);
        void onChecked(String message);
        void onError(String message);
        void onTransient(String message);
    }

    public HomeStream(Activity parent, Listener listener) {
        this.context = parent.getApplicationContext();
        this.listener = listener;
        this.trust = context.getSharedPreferences(TRUST, Context.MODE_PRIVATE);
    }

    public static boolean isHomeAddress(String address) {
        return address != null && address.matches("192[.]168[.]1[.][1-9][0-9]{0,2}")
                && Integer.parseInt(address.substring(address.lastIndexOf('.') + 1)) <= 254;
    }

    public static boolean isRemoteAddress(String address) {
        // Canonical IPv4 only. No hostnames, abbreviated forms, ports or octal octets.
        if (address == null || !address.matches("100[.](?:6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])"
                + "(?:[.](?:0|[1-9][0-9]?|1[0-9]{2}|2[0-4][0-9]|25[0-5])){2}")) return false;
        // https://tailscale.com/docs/reference/reserved-ip-addresses
        return !address.startsWith("100.100.0.") && !address.startsWith("100.100.100.")
                && !address.startsWith("100.115.92.") && !address.startsWith("100.115.93.")
                && !address.equals("100.101.102.103")
                && !address.equals("100.64.0.0") && !address.equals("100.127.255.255");
    }

    // The Game activity makes its own serverinfo request before launch/resume. Validate
    // that response against current pairing state, even if Android restored an old intent.
    public static boolean isTrustedRemoteHost(Context context, ComputerDetails host, X509Certificate cert) {
        SharedPreferences saved = context.getSharedPreferences(TRUST, Context.MODE_PRIVATE);
        return HOST.equals(host.name) && host.httpsPort == TLS_PORT && host.pairState == PairState.PAIRED
                && host.uuid != null && !host.uuid.isEmpty() && host.uuid.equals(saved.getString("uuid", null))
                && cert != null && cert.equals(savedCertificate(saved));
    }

    public boolean hasPairing() {
        return trust.contains("cert") && trust.contains("uuid");
    }

    public synchronized void connect(String ipv4) {
        connect(ipv4, false);
    }

    public synchronized void connect(String ipv4, boolean testOnly) {
        startAttempt(ipv4, testOnly, false);
    }

    public synchronized void recover(String ipv4) {
        startAttempt(ipv4, false, true);
    }

    private void startAttempt(String ipv4, boolean testOnly, boolean resumeOnly) {
        String target = ipv4 == null ? "" : ipv4.trim();
        if (current != null && current.ip.equals(target) && current.testOnly == testOnly
                && current.resumeOnly == resumeOnly) return;
        cancel();
        current = new Attempt(target, testOnly, resumeOnly);
        current.start();
    }

    public synchronized void cancel() {
        Attempt old = current;
        current = null;
        if (old != null) {
            old.interrupt();
            NvHTTP client = old.http;
            if (client != null) client.cancelHomeCalls();
        }
    }

    /** Forget only this app's trusted host. Never cancel a session or unpair other clients. */
    public synchronized void forget() {
        cancel();
        trust.edit().clear().apply();
    }

    private static X509Certificate savedCertificate(SharedPreferences trust) {
        if (!trust.contains("cert") || !trust.contains("uuid")) return null;
        try {
            byte[] encoded = Base64.decode(trust.getString("cert", ""), Base64.NO_WRAP);
            return (X509Certificate) CertificateFactory.getInstance("X.509")
                    .generateCertificate(new ByteArrayInputStream(encoded));
        } catch (CertificateException | IllegalArgumentException e) {
            return null;
        }
    }

    private static final class Problem extends Exception {
        Problem(String message) { super(message); }
    }

    private final class Attempt extends Thread {
        private final String ip;
        private final boolean remote;
        private final boolean testOnly;
        private final boolean resumeOnly;
        private volatile NvHTTP http;
        private LimelightCryptoProvider crypto;
        private ComputerDetails.AddressTuple address;
        private String id;

        Attempt(String ip, boolean testOnly, boolean resumeOnly) {
            super("HomeStream");
            this.ip = ip;
            this.remote = isRemoteAddress(ip);
            this.testOnly = testOnly;
            this.resumeOnly = resumeOnly;
        }

        private void check() throws InterruptedException {
            if (current != this || isInterrupted()) throw new InterruptedException();
        }

        // A canceled request may still finish inside OkHttp. Never deliver its callbacks.
        private void post(boolean terminal, Runnable event) {
            main.post(() -> {
                if (current != this) return;
                if (terminal) current = null;
                event.run();
            });
        }

        private void status(String text) { post(false, () -> listener.onStatus(text)); }
        private void error(String text) { post(true, () -> listener.onError(text)); }
        private void networkFailure(String text) {
            if (resumeOnly) post(true, () -> listener.onTransient(text));
            else error(text);
        }

        @Override public void run() {
            try {
                if (!remote && !isHomeAddress(ip)) throw new Problem("请输入家中电脑的局域网或 Tailscale IPv4 地址。");
                if (testOnly && !remote) throw new Problem("请先选择异地电脑。");
                if (remote) {
                    if (savedCertificate(trust) == null || trust.getString("uuid", "").isEmpty())
                        throw new Problem(REMOTE_PAIR);
                    status("正在检查 Tailscale 连接…");
                    RemoteNetwork.requireRoute(context, ip);
                }
                status(remote ? "正在通过 Tailscale 连接家中电脑…" : "正在连接家中电脑…");
                address = new ComputerDetails.AddressTuple(ip, NvHTTP.DEFAULT_HTTP_PORT);
                crypto = PlatformBinding.getCryptoProvider(context);
                id = new IdentityManager(context).getUniqueId();
                check();
                Intent intent = prepare();
                if (intent == null) {
                    post(true, () -> listener.onChecked("配对成功。准备好后，点「开始游戏」。"));
                    return;
                }
                if (!testOnly) HomeRenderer.ensureReady(context);
                check();
                if (testOnly) {
                    String result = "检测通过 · " + http.homeProgress.route() +
                            "。电脑证书、配对和 GTA6 入口均已确认。未启动游戏。";
                    post(true, () -> listener.onChecked(result));
                } else post(true, () -> listener.onReady(intent));
            } catch (InterruptedException ignored) {
                // Cancellation is silent.
            } catch (Problem problem) {
                error(problem.getMessage());
            } catch (RemoteNetwork.Unavailable e) {
                networkFailure(e.getMessage());
            } catch (HostHttpResponseException e) {
                int code = e.getErrorCode();
                error(remote && (code == 401 || code == 403) ? REMOTE_MISMATCH
                        : "电脑未完成请求（" + code + "）。请查看电脑端的串流状态。");
            } catch (SSLException e) {
                error(remote ? REMOTE_MISMATCH : "无法验证主机身份。请核对电脑地址，再重新配对。");
            } catch (SocketTimeoutException e) {
                networkFailure(remote && http != null ? http.homeProgress.timeout()
                        : "主机响应超时，请检查电脑端服务后重试。");
            } catch (IOException e) {
                networkFailure(remote ? "异地连接未完成。请检查两端的 Tailscale、电脑地址和异地串流授权。"
                        : "连接未完成，请检查家庭 Wi-Fi、电脑地址和串流服务后重试。");
            } catch (Exception e) {
                error("无法读取主机信息，请确认电脑端家庭串流服务已开启。");
            }
        }

        private PairState pairOnce(PairingManager manager, String info) throws Exception {
            String pin = PairingManager.generatePinString();
            check();
            post(false, () -> listener.onPin(pin));
            long start = SystemClock.elapsedRealtime();
            try {
                return manager.pair(info, pin);
            } catch (HostHttpResponseException e) {
                // Both HTTP errors and status_code in Moonlight XML reach this handler.
                // Never show server-supplied text or URLs containing handshake data.
                int code = e.getErrorCode();
                switch (code) {
                    case 409:
                        throw new Problem(PENDING + "（409）");
                    case 423:
                    case 429:
                    case 503:
                        throw new Problem("电脑正忙（" + code + "）。请稍后再连接一次。");
                    case 408:
                    case 410:
                    case 504:
                        throw new Problem("配对请求已过期或超时（" + code + "）。请重新连接获取新码。");
                    case 401:
                    case 403:
                        throw new Problem("电脑拒绝了配对（" + code + "）。请核对电脑地址和电脑端提示。");
                    default:
                        throw new Problem("电脑未完成配对（" + code + "）。请查看电脑端的配对提示。");
                }
            } catch (SSLException e) {
                throw e;
            } catch (IOException e) {
                long elapsed = SystemClock.elapsedRealtime() - start;
                // A returned certificate only identifies the phase. It is not trusted here.
                boolean waiting = manager.getPairedCert() == null;
                boolean timeout = e instanceof SocketTimeoutException;
                if (waiting && timeout && elapsed >= NvHTTP.HOME_PIN_WAIT_MS) {
                    throw new Problem("已等待电脑确认 4 分钟。请重新连接获取新码，旧码不再使用。");
                }
                String duration = elapsed < 1000 ? "不到 1 秒" : elapsed / 1000 + " 秒";
                String phase = waiting ? "等待电脑确认时" : "验证配对时";
                String reason = timeout ? "响应超时" : "连接中断";
                throw new Problem(phase + reason + "（用时" + duration
                        + "）。请检查家庭 Wi-Fi 和电脑端提示，等旧请求消失后再连接。");
            }
        }

        private Intent prepare() throws Exception {
            X509Certificate cert = savedCertificate(trust);
            if (remote) {
                String uuid = trust.getString("uuid", "");
                if (cert == null || uuid.isEmpty()) throw new Problem(REMOTE_PAIR);
                // Never enter LAN re-pairing on a remote 401, TLS failure or identity mismatch.
                return authenticatedGame(cert, uuid, false);
            }
            if (resumeOnly) {
                // Switching size on the LAN can only resume the already paired game.
                // A stale authorization must not start a new PIN exchange on a timer.
                String uuid = trust.getString("uuid", "");
                if (cert == null || uuid.isEmpty()) throw new Problem("请先在首页重新配对电脑。");
                return authenticatedGame(cert, uuid, false);
            }
            if (cert != null) {
                try {
                    return authenticatedGame(cert, trust.getString("uuid", ""), false);
                } catch (HostHttpResponseException e) {
                    if (e.getErrorCode() != 401 && e.getErrorCode() != 403) throw e;
                } catch (SSLException invalidTrust) {
                    // A new server certificate is accepted only through a fresh PIN exchange.
                }
                status("电脑授权已变更，请重新配对。");
            }
            check();
            http = new NvHTTP(address, TLS_PORT, id, null, crypto);
            String info = readInfo();
            ComputerDetails host = checkHost(info);
            PairingManager manager = http.getPairingManager();
            PairState state = pairOnce(manager, info);
            check();
            if (state == PairState.PIN_WRONG) throw new Problem("配对码不正确，请重试并输入新的四位码。");
            if (state == PairState.ALREADY_IN_PROGRESS) throw new Problem(PENDING);
            if (state != PairState.PAIRED || manager.getPairedCert() == null) {
                throw new Problem("配对未通过，请重试并在电脑上确认新的配对码。");
            }
            cert = manager.getPairedCert();
            // The upstream pairing challenge has verified the certificate. Retain it even
            // if Wi-Fi drops while refreshing the session or fetching the app list.
            synchronized (HomeStream.this) {
                check();
                trust.edit().putString("uuid", host.uuid)
                        .putString("cert", Base64.encodeToString(cert.getEncoded(), Base64.NO_WRAP)).apply();
            }
            status("正在确认配对结果…");
            return authenticatedGame(cert, host.uuid, true);
        }

        private String readInfo() throws Exception {
            check();
            if (remote) status("正在验证异地电脑 · TCP 47984…");
            try {
                return http.getServerInfo(remote);
            } catch (HostHttpResponseException | SSLException | RemoteNetwork.Unavailable e) {
                throw e;
            } catch (IOException transientFailure) {
                if (remote && http.homeProgress.tryOtherRoute())
                    status("首次连接未成功，正在通过另一种 VPN 连接方式重试…");
                Thread.sleep(450);
                check();
                return http.getServerInfo(remote);
            }
        }

        private Iterable<NvApp> readApps() throws Exception {
            if (remote) status("已验证电脑，正在读取 GTA6 入口…");
            try {
                return http.getAppList();
            } catch (SocketTimeoutException e) {
                if (!remote) throw e;
                check();
                http.homeProgress.tryOtherRoute();
                status("读取游戏列表超时，正在重试…");
                return http.getAppList();
            }
        }

        private ComputerDetails checkHost(String info) throws Exception {
            ComputerDetails details = http.getComputerDetails(info);
            if (!HOST.equals(details.name) || details.httpsPort != TLS_PORT
                    || details.uuid == null || details.uuid.isEmpty()) {
                throw new Problem("该地址不是 GTA6 Home 主机，请在电脑端核对地址。");
            }
            return details;
        }

        private Intent authenticatedGame(X509Certificate cert, String uuid, boolean justPaired) throws Exception {
            check();
            http = new NvHTTP(address, TLS_PORT, id, cert, crypto).withHomeContext(context);
            String serverInfo = readInfo();
            ComputerDetails host = checkHost(serverInfo);
            for (int i = 0; i < 2 && justPaired && host.pairState != PairState.PAIRED; i++) {
                Thread.sleep(i == 0 ? 450 : 1000);
                host = checkHost(readInfo());
            }
            if (host.pairState != PairState.PAIRED || !uuid.equals(host.uuid)) {
                if (remote) throw new Problem(REMOTE_MISMATCH);
                if (justPaired) throw new Problem("电脑尚未确认授权，请稍后重试。");
                throw new HostHttpResponseException(401, "Pairing required");
            }
            check();
            // A fresh PIN authorizes this computer only. A later Play tap fetches the app list.
            if (justPaired) return null;
            // Always use the authenticated HTTPS app list. Do not trust IDs from the UI or cache.
            NvApp game = null;
            for (NvApp app : readApps()) {
                if (!GAME.equals(app.getAppName())) continue;
                if (game != null || app.getAppId() <= 0) throw new Problem("电脑端 GTA6 入口重复或无效，请检查配置。");
                game = app;
            }
            if (game == null) throw new Problem("电脑端未发布 GTA6 入口，请重启家庭串流服务。");
            if (remote) http.homeProgress.verified(ip);
            if (resumeOnly && host.runningGameId == 0)
                throw new Problem("原游戏会话已结束。要重新启动，请点「开始游戏」。");
            if (!testOnly && host.runningGameId != 0 && host.runningGameId != game.getAppId()) {
                throw new Problem("电脑正在串流其他应用，请先在原设备上结束该会话。");
            }
            check();
            return new Intent(context, Game.class)
                    .putExtra("homeSupports4K", http.supports4K(serverInfo))
                    .putExtra("homeResumeOnly", resumeOnly)
                    .putExtra(Game.EXTRA_HOST, ip)
                    .putExtra(Game.EXTRA_PORT, address.port)
                    .putExtra(Game.EXTRA_HTTPS_PORT, TLS_PORT)
                    .putExtra(Game.EXTRA_APP_NAME, GAME)
                    .putExtra(Game.EXTRA_APP_ID, game.getAppId())
                    .putExtra(Game.EXTRA_APP_HDR, game.isHdrSupported())
                    .putExtra(Game.EXTRA_UNIQUEID, id)
                    .putExtra(Game.EXTRA_PC_UUID, host.uuid)
                    .putExtra(Game.EXTRA_PC_NAME, host.name)
                    .putExtra(Game.EXTRA_SERVER_CERT, cert.getEncoded());
        }
    }
}
