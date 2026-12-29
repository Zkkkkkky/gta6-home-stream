package com.limelight;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.InetAddresses;
import android.net.LinkAddress;
import android.net.LinkProperties;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.RouteInfo;
import android.os.Build;

import java.io.IOException;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.InetSocketAddress;

/** Route checks for the calling app. Device identity is checked separately with the LAN pairing. */
public final class RemoteNetwork {
    private RemoteNetwork() {}

    public static final class Unavailable extends IOException {
        private Unavailable() {
            super("请开启手机上的 Tailscale，确认两端已联网，且串流应用未被排除在 VPN 外。");
        }
    }

    // Called from a worker before each control request and before starting the native stream.
    // Don't bind the whole process: that would also change routing for home LAN and updates.
    public static Network requireRoute(Context context, String ip) throws Unavailable {
        if (context == null || !HomeStream.isRemoteAddress(ip)) throw new Unavailable();
        try {
            ConnectivityManager manager = context.getSystemService(ConnectivityManager.class);
            Network vpn = manager.getActiveNetwork();
            if (vpn == null) throw new Unavailable();
            NetworkCapabilities caps = manager.getNetworkCapabilities(vpn);
            LinkProperties links = manager.getLinkProperties(vpn);
            if (caps == null || !caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN) || links == null)
                throw new Unavailable();

            InetAddress peer = InetAddresses.parseNumericAddress(ip);
            RouteInfo best = null;
            for (RouteInfo route : links.getRoutes()) {
                if (route.matches(peer) && (best == null ||
                        route.getDestination().getPrefixLength() > best.getDestination().getPrefixLength()))
                    best = route;
            }
            // A VPN exit node may use a default route with more specific exclusions.
            if (best == null || (Build.VERSION.SDK_INT >= 33 && best.getType() != RouteInfo.RTN_UNICAST))
                throw new Unavailable();

            // Native Moonlight uses unbound UDP sockets. A connect without send performs a
            // kernel route lookup only. Reject CGNAT on cellular, split-tunnel exclusions,
            // the phone's own address, and stale VPN snapshots during a network change.
            try (DatagramSocket probe = new DatagramSocket()) {
                probe.connect(new InetSocketAddress(peer, 47998));
                InetAddress source = probe.getLocalAddress();
                if (peer.equals(source) || !HomeStream.isRemoteAddress(source.getHostAddress()))
                    throw new Unavailable();
                for (LinkAddress address : links.getLinkAddresses()) {
                    if (source.equals(address.getAddress()) && vpn.equals(manager.getActiveNetwork()))
                        return vpn;
                }
            }
        } catch (IOException | RuntimeException ignored) {
            // A missing route, permission error or a disappearing network must all fail closed.
        }
        throw new Unavailable();
    }
}
