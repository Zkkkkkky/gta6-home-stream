package com.limelight;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.InetAddresses;
import android.net.LinkAddress;
import android.net.LinkProperties;
import android.net.Network;

import java.io.IOException;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.Proxy;
import java.net.Socket;
import java.net.SocketAddress;
import java.net.SocketException;

import javax.net.SocketFactory;

/** Plain TCP for OkHttp on devices where explicit Android network selection fails.
 * TLS, the client certificate and the pinned server identity remain in NvHTTP. */
public final class RemoteSockets extends SocketFactory {
    private final Context context;
    private final Network vpn;
    private final String ipv4;
    private final InetSocketAddress target;
    private final InetAddress source;

    public static SocketFactory systemRoute(Context context, Network vpn, String ipv4) throws IOException {
        if (context == null || vpn == null || !HomeStream.isRemoteAddress(ipv4)) throw denied();
        return new RemoteSockets(context, vpn, ipv4);
    }

    private RemoteSockets(Context context, Network vpn, String ipv4) throws IOException {
        this.context = context;
        this.vpn = vpn;
        this.ipv4 = ipv4;
        target = new InetSocketAddress(InetAddresses.parseNumericAddress(ipv4), 47984);
        source = checkedSource();
    }

    private static SocketException denied() {
        return new SocketException("无法确认异地连接的地址或 Tailscale 路由，请检查后重试。");
    }

    private InetAddress checkedSource() throws IOException {
        if (!vpn.equals(RemoteNetwork.requireRoute(context, ipv4))) throw denied();
        ConnectivityManager manager = context.getSystemService(ConnectivityManager.class);
        LinkProperties links = manager == null ? null : manager.getLinkProperties(vpn);
        if (links == null) throw denied();
        // The route probe in requireRoute matched a local VPN address. Require exactly
        // one eligible address so we bind to that same source, never a wildcard.
        InetAddress local = null;
        for (LinkAddress link : links.getLinkAddresses()) {
            InetAddress address = link.getAddress();
            if (!HomeStream.isRemoteAddress(address.getHostAddress())) continue;
            if (local != null || address.equals(target.getAddress())) throw denied();
            local = address;
        }
        if (local == null || !vpn.equals(manager.getActiveNetwork())) throw denied();
        return local;
    }

    @Override public Socket createSocket() {
        return new Socket(Proxy.NO_PROXY) {
            @Override public void connect(SocketAddress endpoint) throws IOException {
                connect(endpoint, 0);
            }

            @Override public void connect(SocketAddress endpoint, int timeout) throws IOException {
                boolean ready = false;
                try {
                    if (!target.equals(endpoint) || isBound() || !source.equals(checkedSource())) throw denied();
                    // Bind only the local IP. Android still uses this app's default VPN route.
                    super.bind(new InetSocketAddress(source, 0));
                    if (!source.equals(getLocalAddress()) || !source.equals(checkedSource())) throw denied();
                    super.connect(target, timeout);
                    if (!source.equals(getLocalAddress()) || !source.equals(checkedSource())) throw denied();
                    ready = true;
                } finally {
                    if (!ready) {
                        try { close(); } catch (IOException ignored) {}
                    }
                }
            }
        };
    }

    // OkHttp uses createSocket() and supplies the resolved address and timeout itself.
    @Override public Socket createSocket(String host, int port) throws IOException { throw denied(); }
    @Override public Socket createSocket(InetAddress host, int port) throws IOException { throw denied(); }
    @Override public Socket createSocket(String host, int port, InetAddress local, int localPort)
            throws IOException { throw denied(); }
    @Override public Socket createSocket(InetAddress host, int port, InetAddress local, int localPort)
            throws IOException { throw denied(); }
}
