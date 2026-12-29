import com.android.apksig.ApkVerifier;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.security.KeyStore;
import java.security.MessageDigest;
import java.security.PrivateKey;
import java.security.Signature;
import java.util.Arrays;
import java.util.Base64;
import java.util.HexFormat;

/** Build-time helper only. The APK signer is also the trust anchor for update.json. */
public final class SignRelease {
    private static final String PACKAGE = "cn.home.streamgateway";
    private static final String ALIAS = "streamgateway";

    public static void main(String[] args) throws Exception {
        if (args.length == 1 && args[0].equals("--syntax-only")) return;
        if (args.length != 5) throw new IllegalArgumentException(
                "Expected APK, keystore, versionCode, versionName and output file");
        Path apk = Path.of(args[0]);
        int code = Integer.parseInt(args[2]);
        String name = args[3];
        if (code <= 0 || name.isBlank() || name.chars().anyMatch(c -> c < 32)) {
            throw new IllegalArgumentException("Invalid release version");
        }
        var verified = new ApkVerifier.Builder(apk.toFile()).build().verify();
        var certs = verified.getSignerCertificates();
        if (!verified.isVerified() || certs.size() != 1) {
            throw new SecurityException("Expected one verified APK signer");
        }
        char[] password = System.getenv("STREAMGATEWAY_SIGN_PASS").toCharArray();
        PrivateKey key;
        try (InputStream source = Files.newInputStream(Path.of(args[1]))) {
            KeyStore store = KeyStore.getInstance("PKCS12");
            store.load(source, password);
            if (!certs.get(0).equals(store.getCertificate(ALIAS))) {
                throw new SecurityException("The APK signer does not match the release certificate");
            }
            key = (PrivateKey) store.getKey(ALIAS, password);
        } finally {
            Arrays.fill(password, '\0');
        }
        long size = Files.size(apk);
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        try (InputStream in = Files.newInputStream(apk)) {
            byte[] buffer = new byte[65536];
            for (int count; (count = in.read(buffer)) != -1;) digest.update(buffer, 0, count);
        }
        String hash = HexFormat.of().formatHex(digest.digest());
        byte[] content = (PACKAGE + "\n" + code + "\n" + name + "\n" + size + "\n" + hash + "\n")
                .getBytes(StandardCharsets.UTF_8);
        Signature signer = Signature.getInstance("SHA256withRSA");
        signer.initSign(key);
        signer.update(content);
        byte[] signature = signer.sign();
        signer.initVerify(certs.get(0).getPublicKey());
        signer.update(content);
        if (!signer.verify(signature)) throw new SecurityException("Update signature did not verify");

        String json = "{\"package\":\"" + PACKAGE + "\",\"versionCode\":" + code
                + ",\"versionName\":\"" + name.replace("\\", "\\\\").replace("\"", "\\\"")
                + "\",\"size\":" + size + ",\"sha256\":\"" + hash + "\",\"signature\":\""
                + Base64.getEncoder().encodeToString(signature) + "\"}";
        Files.writeString(Path.of(args[4]), json, StandardCharsets.UTF_8, StandardOpenOption.CREATE_NEW);
    }
}
