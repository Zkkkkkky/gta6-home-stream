"""Offline regression tests for the Android overlay. No device, network or signing material."""

from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
ANDROID = ROOT / "android"
JAVA = ANDROID / "src/com/limelight"
SOURCE = ROOT / "source/moonlight-android-12.2-full.zip"
PREFIX = "moonlight-android-12.2/app/src/main/java/com/limelight/"
FILES = ("Game.java", "nvstream/NvConnection.java", "nvstream/http/NvHTTP.java",
         "nvstream/http/PairingManager.java", "utils/Dialog.java", "preferences/StreamSettings.java")


class RemotePatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        runtime = ROOT / "runtime"
        runtime.mkdir(exist_ok=True)
        tmp = TemporaryDirectory(dir=runtime)
        cls.addClassCleanup(tmp.cleanup)
        cls.stage = Path(tmp.name)
        target = cls.stage / "com/limelight"
        with ZipFile(SOURCE) as source:
            for name in FILES:
                path = target / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(source.read(PREFIX + name))
        subprocess.run([sys.executable, "-B", str(ANDROID / "patch_moonlight.py"), str(cls.stage)], check=True)
        cls.game, cls.conn, cls.http, cls.pair, *_ = [
            (target / name).read_text(encoding="utf-8") for name in FILES]
        cls.home = (JAVA / "HomeStream.java").read_text(encoding="utf-8")

    def test_pairing_stays_on_home_lan(self):
        prepare = self.home.split("private Intent prepare()", 1)[1].split("private String readInfo()", 1)[0]
        remote = prepare.split("if (remote) {", 1)[1].split("}", 1)[0]
        self.assertIn("cert == null || uuid.isEmpty()", remote)
        self.assertIn("return authenticatedGame(cert, uuid, false);", remote)
        self.assertNotIn("catch", remote)
        self.assertLess(prepare.index(remote), prepare.index("pairOnce("))
        self.assertNotIn("http.unpair();", self.pair)

    def test_only_pinned_control_requests(self):
        check = self.http.split("public void checkServerTrusted", 1)[1].split("defaultTrustManager.", 1)[0]
        self.assertIn("if (isRemoteHost())", check)
        self.assertIn("!serverCert.equals(certs[0])", check)
        self.assertIn("throw new CertificateException", check)
        self.assertIn("!isRemoteHost() && e.getErrorCode() == 401", self.http)
        self.assertIn("!isRemoteHost() && HttpsURLConnection.getDefaultHostnameVerifier()", self.http)
        self.assertIn(".followRedirects(false).followSslRedirects(false)", self.http)
        policy = self.http.split("if (serverCert == null || !baseUrl.isHttps()", 1)[1].split("HttpUrl completeUrl =", 1)[0]
        self.assertIn("baseUrl.port() != DEFAULT_HTTPS_PORT", policy)
        self.assertIn("socketFactory(vpn.getSocketFactory())", policy)
        for endpoint in ("serverinfo", "applist", "launch", "resume"):
            self.assertIn(f'"{endpoint}".equals(path)', policy)
        for endpoint in ("pair", "unpair", "cancel"):
            self.assertNotIn(f'"{endpoint}".equals(path)', policy)

    def test_stream_rechecks_identity_and_route(self):
        self.assertIn("host.uuid.equals(saved.getString", self.home)
        self.assertIn("cert.equals(savedCertificate(saved))", self.home)
        self.assertLess(self.conn.index("isTrustedRemoteHost("), self.conn.index("h.launchApp("))
        self.assertIn('"rtspenc://" + context.serverAddress.address + ":48010"', self.conn)
        self.assertLess(self.conn.index("RemoteNetwork.requireRoute("), self.conn.index("MoonBridge.startConnection("))
        self.assertIn("remoteStream ? 1024 : 1392", self.game)
        self.assertIn("remoteStream ? StreamConfiguration.STREAM_CFG_REMOTE : StreamConfiguration.STREAM_CFG_AUTO", self.game)
        route = (JAVA / "RemoteNetwork.java").read_text(encoding="utf-8")
        for item in ("TRANSPORT_VPN", "route.matches(peer)", "RouteInfo.RTN_UNICAST",
                     "source.equals(address.getAddress())", "vpn.equals(manager.getActiveNetwork())"):
            self.assertIn(item, route)
        self.assertNotIn("bindProcessToNetwork(", route)

    def test_address_boundaries_and_session_limits(self):
        # Exercise the exact Java predicates and staged quality block without Android stubs.
        java = shutil.which("java") or ROOT.parent / "串流项目/build/android-tools/jdk-17.0.21.1+2/bin/java.exe"
        if not Path(java).is_file():
            self.skipTest("Install JDK 17 to run the isolated Java checks")
        predicates = self.home[self.home.index("public static boolean isHomeAddress"):
                               self.home.index("public static boolean isTrustedRemoteHost")]
        limits = self.game[self.game.index("if (remoteStream &&"):self.game.index("tombstonePrefs = Game.this")]
        source = self.stage / "Check.java"
        source.write_text("""
class Check {
    """ + predicates + """
    int width, height, fps, bitrate;
    boolean saver;
    Check getIntent() { return this; }
    boolean getBooleanExtra(String key, boolean otherwise) {
        if (!key.equals("remoteDataSaver") || otherwise) throw new AssertionError();
        return saver;
    }
    void configure(boolean remoteStream) {
        Check prefConfig = this;
        """ + limits + """
    }
    void expect(boolean remote, boolean save, int w, int h, int f, int b, int ew, int eh, int ef, int eb) {
        width = w; height = h; fps = f; bitrate = b; saver = save;
        configure(remote);
        if (width != ew || height != eh || fps != ef || bitrate != eb) throw new AssertionError();
    }
    public static void main(String[] args) {
        for (String ip : new String[]{"100.64.0.1", "100.127.255.254", "100.91.12.253", "100.115.94.0",
                                    "100.100.101.100", "100.101.102.104"}) {
            if (!isRemoteAddress(ip) || isHomeAddress(ip)) throw new AssertionError(ip);
        }
        for (String ip : new String[]{null, "", "100.64.0.0", "100.127.255.255",
                    "100.63.255.255", "100.128.0.0", "100.64.256.1",
                    "100.100.0.1", "100.100.100.100", "100.100.100.255", "100.115.92.0",
                    "100.115.93.255", "100.101.102.103", "100.64.00.9", "100.64.1.2:47984",
                    "100.64.1.2 ", " 100.64.1.2", "100.64.1", "100.64.1.2.example", "127.0.0.1",
                    "192.168.1.1", "100.64.1.256", "example.com", "::ffff:100.64.1.2"}) {
            if (isRemoteAddress(ip)) throw new AssertionError(ip);
        }
        if (!isHomeAddress("192.168.1.1") || !isHomeAddress("192.168.1.254")
                || isHomeAddress("192.168.1.255") || isHomeAddress("192.168.2.1")) throw new AssertionError();
        Check c = new Check();
        c.expect(false, true, 1920,1080,120,20000, 1920,1080,120,20000);
        c.expect(true, false, 1920,1080,120,20000, 1920,1080,120,20000);
        c.expect(true, true, 1920,1080,120,20000, 1280,720,60,8000);
        c.expect(true, true, 3840,2160,30,5000, 1280,720,30,5000);
        c.expect(true, true, 640,360,30,3000, 640,360,30,3000);
        c.expect(true, true, 2560,1080,90,12000, 1280,540,60,8000);
    }
}
""", encoding="utf-8")
        subprocess.run([str(java), "-Dfile.encoding=UTF-8", "--source", "17", str(source)], check=True)


if __name__ == "__main__":
    unittest.main()
