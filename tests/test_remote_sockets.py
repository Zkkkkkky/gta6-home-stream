"""Exercise the Android fallback TCP factory offline with a fake Java SocketImpl."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "android/src/com/limelight"

STUBS = {
    "android/content/Context.java": """
        package android.content;
        public class Context {
            public final android.net.ConnectivityManager cm = new android.net.ConnectivityManager();
            public <T> T getSystemService(Class<T> type) { return type.cast(cm); }
        }
    """,
    "android/net/Network.java": "package android.net; public record Network(int id) {}",
    "android/net/LinkAddress.java": "package android.net; public record LinkAddress(java.net.InetAddress getAddress) {}",
    "android/net/LinkProperties.java": """
        package android.net;
        public record LinkProperties(java.util.List<LinkAddress> getLinkAddresses) {}
    """,
    "android/net/ConnectivityManager.java": """
        package android.net;
        public class ConnectivityManager {
            public Network active;
            public LinkProperties links;
            public Network getActiveNetwork() { return active; }
            public LinkProperties getLinkProperties(Network vpn) { return links; }
        }
    """,
    "android/net/InetAddresses.java": """
        package android.net;
        import java.net.*;
        public class InetAddresses {
            public static InetAddress parseNumericAddress(String ip) {
                String[] parts = ip.split("[.]");
                byte[] raw = new byte[4];
                for (int i=0; i<4; i++) raw[i] = (byte)Integer.parseInt(parts[i]);
                try { return InetAddress.getByAddress(raw); }
                catch (UnknownHostException impossible) { throw new AssertionError(); }
            }
        }
    """,
    "com/limelight/RemoteNetwork.java": """
        package com.limelight;
        public class RemoteNetwork {
            public static android.net.Network route;
            public static android.net.Network requireRoute(android.content.Context c, String ip)
                    throws java.io.IOException {
                if (route == null) throw new java.io.IOException("No VPN");
                return route;
            }
        }
    """,
}

CHECK = """
package com.limelight;
import android.content.Context;
import android.net.*;
import java.net.*;
import java.io.*;
import java.util.List;
import javax.net.SocketFactory;

public class Check {
    static final Context ctx = new Context();
    static final Network vpn = new Network(7);
    static final String pc = "100.70.80.90";
    static final InetAddress peer = InetAddresses.parseNumericAddress(pc);
    static final InetAddress local = InetAddresses.parseNumericAddress("100.70.80.91");
    static final InetAddress other = InetAddresses.parseNumericAddress("100.70.80.92");
    static final InetSocketAddress target = new InetSocketAddress(peer, 47984);
    static int connects, lastTimeout;
    static Runnable afterBind, afterConnect;
    static InetAddress bound;

    static class Offline extends SocketImpl {
        protected void create(boolean stream) {}
        protected void bind(InetAddress source, int port) {
            if (!source.equals(local) || port != 0) throw new AssertionError("Wrong bind");
            bound = source;
            afterBind.run();
        }
        protected void connect(SocketAddress dest, int timeout) throws IOException {
            if (!target.equals(dest) || !local.equals(bound)) throw new AssertionError("Wrong destination");
            connects++;
            lastTimeout = timeout;
            if (timeout == 123) throw new SocketTimeoutException("test timeout");
            afterConnect.run();
        }
        public Object getOption(int id) { return id == SO_BINDADDR ? bound : null; }
        public void setOption(int id, Object value) {}
        protected void close() {}
        protected void connect(String host, int port) { throw new AssertionError(); }
        protected void connect(InetAddress host, int port) { throw new AssertionError(); }
        protected void listen(int n) { throw new AssertionError(); }
        protected void accept(SocketImpl s) { throw new AssertionError(); }
        protected void sendUrgentData(int n) { throw new AssertionError(); }
        protected int available() { return 0; }
        protected InputStream getInputStream() { throw new AssertionError("No TLS or application data"); }
        protected OutputStream getOutputStream() { throw new AssertionError("No TLS or application data"); }
    }
    static void reset() {
        ctx.cm.active = RemoteNetwork.route = new Network(7);
        ctx.cm.links = new LinkProperties(List.of(new LinkAddress(local)));
        afterBind = afterConnect = () -> {};
        bound = null;
        connects = 0;
    }
    interface Attempt { void run() throws IOException; }
    static void denied(Attempt attempt) throws IOException {
        try { attempt.run(); throw new AssertionError("Unexpected success"); }
        catch (IOException expected) {}
    }
    static void blocked(SocketFactory factory, SocketAddress address, int expectedConnects) throws IOException {
        Socket socket = factory.createSocket();
        denied(() -> socket.connect(address, 5000));
        if (!socket.isClosed() || connects != expectedConnects) throw new AssertionError("Route leaked");
        reset();
    }
    @SuppressWarnings("deprecation")
    public static void main(String[] args) throws Exception {
        // All TCP calls in this short-lived JVM use the in-memory implementation above.
        Socket.setSocketImplFactory(Offline::new);
        reset();
        SocketFactory f = RemoteSockets.systemRoute(ctx, vpn, pc);
        switch (args[0]) {
        case "allowed":
            try (Socket s = f.createSocket()) {
                s.connect(target, 4321);
                if (!s.isConnected() || s.isClosed() || connects != 1 || lastTimeout != 4321)
                    throw new AssertionError();
            }
            Socket timed = f.createSocket();
            try { timed.connect(target, 123); throw new AssertionError(); }
            catch (SocketTimeoutException expected) { if (!timed.isClosed()) throw new AssertionError(); }
            break;
        case "endpoints":
            denied(() -> RemoteSockets.systemRoute(ctx, vpn, "192.168.1.10"));
            denied(() -> RemoteSockets.systemRoute(ctx, vpn, "100.100.100.100"));
            denied(() -> RemoteSockets.systemRoute(ctx, null, pc));
            blocked(f, new InetSocketAddress(peer, 47989), 0);
            blocked(f, new InetSocketAddress(other, 47984), 0);
            blocked(f, InetSocketAddress.createUnresolved(pc, 47984), 0);
            denied(() -> f.createSocket(pc, 47984));
            denied(() -> f.createSocket(peer, 47984));
            denied(() -> f.createSocket(pc, 47984, local, 0));
            denied(() -> f.createSocket(peer, 47984, local, 0));
            break;
        case "before":
            RemoteNetwork.route = null;
            blocked(f, target, 0);
            RemoteNetwork.route = new Network(8);
            blocked(f, target, 0);
            ctx.cm.links = new LinkProperties(List.of(new LinkAddress(other)));
            blocked(f, target, 0);
            ctx.cm.links = new LinkProperties(List.of(new LinkAddress(local), new LinkAddress(other)));
            blocked(f, target, 0);
            afterBind = () -> ctx.cm.active = new Network(9);
            blocked(f, target, 0);
            break;
        case "after":
            afterConnect = () -> RemoteNetwork.route = null;
            blocked(f, target, 1);
            afterConnect = () -> ctx.cm.active = new Network(8);
            blocked(f, target, 1);
            afterConnect = () -> ctx.cm.links = null;
            blocked(f, target, 1);
            afterConnect = () -> bound = other;
            blocked(f, target, 1);
            break;
        default: throw new AssertionError();
        }
    }
}
"""


class RemoteSocketTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        exe = "javac.exe" if os.name == "nt" else "javac"
        javac = Path(shutil.which(exe) or ROOT.parent / "串流项目/build/android-tools/jdk-17.0.21.1+2/bin" / exe)
        if not javac.is_file():
            raise unittest.SkipTest("JDK 17 required for offline Android socket tests")
        cls.java = javac.with_name("java.exe" if os.name == "nt" else "java")
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.stage = Path(tmp.name)
        home = (SRC / "HomeStream.java").read_text(encoding="utf-8")
        start = home.index("public static boolean isRemoteAddress(")
        predicate = home[start:home.index("\n    }", start) + 6]
        sources = dict(STUBS, **{
            "com/limelight/HomeStream.java": "package com.limelight; class HomeStream {" + predicate + "}",
            "com/limelight/Check.java": CHECK,
        })
        for relative, text in sources.items():
            path = cls.stage / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        subprocess.run([javac, "--release", "17", "-encoding", "UTF-8", "-proc:none", "-d", cls.stage,
                        SRC / "RemoteSockets.java", *sources], cwd=cls.stage, check=True)

    def verify(self, scenario):
        subprocess.run([self.java, "-cp", self.stage, "com.limelight.Check", scenario], check=True, timeout=10)

    def test_only_verified_peer_and_port(self):
        self.verify("endpoints")

    def test_route_changes_before_connect(self):
        self.verify("before")

    def test_route_changes_after_connect(self):
        self.verify("after")

    def test_valid_socket_and_timeout(self):
        self.verify("allowed")


if __name__ == "__main__":
    unittest.main()
