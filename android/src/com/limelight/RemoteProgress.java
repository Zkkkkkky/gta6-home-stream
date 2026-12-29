package com.limelight;

import android.os.SystemClock;
import okhttp3.Call;
import okhttp3.EventListener;
import okhttp3.Handshake;
import okhttp3.Response;

/** A single NvHTTP performs one request at a time. Never log URLs or credentials. */
public final class RemoteProgress extends EventListener {
    private static volatile String preferExplicitFor;
    private Boolean system;
    private String step;
    private long start;
    private volatile int phase;

    public boolean begin(String host, String path) {
        if (system == null) system = !host.equals(preferExplicitFor);
        step = "applist".equals(path) ? "游戏列表" : "主机信息";
        start = SystemClock.elapsedRealtime();
        phase = 0;
        return system;
    }

    @Override public void secureConnectStart(Call call) { phase = 1; }
    @Override public void secureConnectEnd(Call call, Handshake handshake) { phase = 2; }
    @Override public void responseHeadersEnd(Call call, Response response) { phase = 3; }

    public boolean tryOtherRoute() {
        if (system == null || phase != 0) return false;
        system = !system;
        return true;
    }

    // Share the successful route with Game's separate NvHTTP only in this process.
    public void verified(String host) {
        if (system != null) preferExplicitFor = system ? null : host;
    }

    public String route() { return Boolean.FALSE.equals(system) ? "专网绑定" : "系统 VPN"; }

    public String timeout() {
        long seconds = Math.max(1, (SystemClock.elapsedRealtime() - start + 500) / 1000);
        String context = "（" + step + " · " + route() + " · " + seconds + " 秒）";
        if (phase == 0) return "电脑 TCP 47984 未响应" + context +
                "。请检查手机 Tailscale 是否保持连接，并核对电脑授权的手机地址。";
        if (phase == 1) return "电脑已接通，但 TLS 握手超时" + context + "。请检查专网连接和电脑端 Sunshine。";
        return "已建立加密连接，" + (phase == 2 ? "等待电脑响应超时" : "接收数据超时") + context + "。";
    }
}
