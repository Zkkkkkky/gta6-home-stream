package cn.home.streamgateway;

import android.content.Context;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.SigningInfo;
import android.os.SystemClock;
import android.util.JsonReader;
import android.util.JsonToken;

import com.limelight.HomeStream;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.ProtocolException;
import java.net.Proxy;
import java.net.SocketException;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.Signature;
import java.security.cert.CertificateFactory;
import java.util.Base64;
import java.util.HashMap;
import java.util.Map;

/** Blocking LAN update client. Use one instance per attempt and call cancel() from any thread. */
public final class UpdateClient {
    private static final String PACKAGE = "cn.home.streamgateway";
    private static final int MAX_JSON = 8191;
    private static final long MAX_APK = 128L * 1024 * 1024;
    private static final String BAD_RELEASE = "更新信息无效，请在电脑端重新发布更新。";
    private static final String BAD_APK = "安装包与发布信息不符，请重新检查更新。";
    private static final String BAD_SIGNER = "更新签名与当前应用不符，已停止更新。";
    private final Context context;
    private final String ip;
    private volatile boolean canceled;
    private volatile HttpURLConnection active;

    public interface Progress { void onProgress(int percent); }

    public static final class Release {
        public final int versionCode;
        public final String versionName;
        public final long size;
        public final String sha256;
        private final byte[] signature;

        private Release(int code, String name, long bytes, String hash, byte[] signature) {
            versionCode = code;
            versionName = name;
            size = bytes;
            sha256 = hash;
            this.signature = signature;
        }

        private byte[] signedBytes() {
            return (PACKAGE + "\n" + versionCode + "\n" + versionName + "\n"
                    + size + "\n" + sha256 + "\n").getBytes(StandardCharsets.UTF_8);
        }
    }

    public UpdateClient(Context context, String ip) {
        this.context = context.getApplicationContext();
        this.ip = ip;
    }

    public void cancel() {
        canceled = true;
        HttpURLConnection connection = active;
        if (connection != null) {
            // Some Android HTTP stacks drain a response in disconnect().
            // A cancelled check must never hold up the launcher's UI thread.
            new Thread(() -> {
                try { connection.disconnect(); } catch (RuntimeException ignored) {}
            }, "HomeUpdateCancel").start();
        }
    }

    private void ensureActive() throws IOException {
        if (canceled || Thread.currentThread().isInterrupted()) throw new IOException("已取消更新。");
    }

    public synchronized Release check() throws IOException {
        ByteArrayOutputStream buffer = new ByteArrayOutputStream();
        transfer(buffer, null, null);
        Release release = parse(buffer.toByteArray());
        authenticate(release, false);
        ensureActive();
        return release;
    }

    private static Release parse(byte[] data) throws IOException {
        // Reject duplicate keys, coercion of strings to numbers and trailing documents.
        try (JsonReader reader = new JsonReader(new InputStreamReader(
                new ByteArrayInputStream(data), StandardCharsets.UTF_8.newDecoder()))) {
            Map<String, String> values = new HashMap<>();
            reader.beginObject();
            while (reader.hasNext()) {
                String key = reader.nextName();
                boolean number = key.equals("versionCode") || key.equals("size");
                if (reader.peek() != (number ? JsonToken.NUMBER : JsonToken.STRING)
                        || values.put(key, reader.nextString()) != null) throw new IOException(BAD_RELEASE);
            }
            reader.endObject();
            String name = values.get("versionName");
            String hash = values.get("sha256");
            String signature = values.get("signature");
            if (reader.peek() != JsonToken.END_DOCUMENT || values.size() != 6
                    || !PACKAGE.equals(values.get("package")) || name == null || name.trim().isEmpty()
                    || name.matches("(?s).*\\p{C}.*")
                    || hash == null || !hash.matches("[a-f0-9]{64}") || signature == null)
                throw new IOException(BAD_RELEASE);
            int code = Integer.parseInt(values.get("versionCode"));
            long size = Long.parseLong(values.get("size"));
            byte[] bytes = Base64.getDecoder().decode(signature);
            if (code <= 0 || size <= 0 || size > MAX_APK || bytes.length == 0
                    || !Base64.getEncoder().encodeToString(bytes).equals(signature))
                throw new IOException(BAD_RELEASE);
            return new Release(code, name, size, hash, bytes);
        } catch (IOException | RuntimeException invalid) {
            throw new Failure(BAD_RELEASE);
        }
    }

    private static byte[] signer(PackageInfo info) throws IOException {
        SigningInfo signing = info.signingInfo;
        if (signing == null || signing.hasMultipleSigners()) throw new Failure(BAD_SIGNER);
        android.content.pm.Signature[] signers = signing.getApkContentsSigners();
        if (signers == null || signers.length != 1 || signers[0] == null) throw new Failure(BAD_SIGNER);
        return signers[0].toByteArray();
    }

    // Anchor both the release signature and the downloaded APK to the installed signer.
    private byte[] authenticate(Release release, boolean requireUpgrade) throws IOException {
        ensureActive();
        if (release == null) throw new IOException(BAD_RELEASE);
        try {
            if (!PACKAGE.equals(context.getPackageName())) throw new IOException(BAD_SIGNER);
            PackageInfo installed = context.getPackageManager().getPackageInfo(
                    PACKAGE, PackageManager.GET_SIGNING_CERTIFICATES);
            byte[] certificate = signer(installed);
            Signature verifier = Signature.getInstance("SHA256withRSA");
            verifier.initVerify(CertificateFactory.getInstance("X.509")
                    .generateCertificate(new ByteArrayInputStream(certificate)));
            verifier.update(release.signedBytes());
            if (!verifier.verify(release.signature)) throw new Failure(BAD_SIGNER);
            if (requireUpgrade && release.versionCode <= installed.getLongVersionCode())
                throw new IOException("当前应用已是相同或更高版本。");
            return certificate;
        } catch (PackageManager.NameNotFoundException | GeneralSecurityException | RuntimeException e) {
            throw new Failure(BAD_SIGNER);
        }
    }

    public synchronized File download(Release release, Progress progress) throws IOException {
        authenticate(release, true);
        File temporary;
        File target;
        try {
            File dir = new File(context.getCacheDir(), "updates");
            if (!dir.isDirectory() && !dir.mkdirs()) throw new IOException();
            target = new File(dir, "update.apk");
            temporary = File.createTempFile("incoming-", ".apk", dir);
        } catch (IOException | RuntimeException e) {
            throw new Failure("无法创建更新文件，请检查手机存储空间。");
        }
        try {
            try {
                for (int attempt = 0; ; attempt++) {
                    ensureActive();
                    try (FileOutputStream output = new FileOutputStream(temporary)) {
                        transfer(output, release, progress);
                        break;
                    } catch (InterruptedTransfer interrupted) {
                        // One fresh GET for an interrupted body. Never mix two releases
                        // or retry a signature, length or storage error.
                        if (attempt != 0) throw interrupted;
                        ensureActive();
                        if (progress != null) progress.onProgress(0);
                    }
                }
            } catch (Failure e) {
                throw e;
            } catch (IOException | RuntimeException e) {
                ensureActive();
                throw new Failure("无法保存更新文件，请检查手机存储空间。");
            }
            if (progress != null) progress.onProgress(100);
            verifyApk(temporary, release);
            ensureActive();
            try {
                Files.move(temporary.toPath(), target.toPath(),
                        StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
            } catch (IOException | RuntimeException e) {
                throw new Failure("无法保存已验证的安装包，请重新下载。");
            }
            return target;
        } finally {
            temporary.delete();
        }
    }

    static class Failure extends IOException {
        Failure(String message) { super(message); }
    }

    private static final class InterruptedTransfer extends Failure {
        InterruptedTransfer() { super("更新传输中断，请检查家庭 Wi-Fi 和电脑端更新服务。"); }
    }

    private void transfer(OutputStream out, Release release, Progress progress) throws IOException {
        ensureActive();
        if (!HomeStream.isHomeAddress(ip)) throw new Failure("请先填写家中电脑的局域网地址。");
        boolean apk = release != null;
        long limit = apk ? release.size : MAX_JSON;
        long deadline = SystemClock.elapsedRealtime() + (apk ? 180_000L : 12_000L);
        long total = 0;
        HttpURLConnection conn = null;
        try {
            URL url = new URL("http", ip, 48152, apk ? "/GTA6-Home.apk" : "/update.json");
            conn = (HttpURLConnection) url.openConnection(Proxy.NO_PROXY);
            conn.setInstanceFollowRedirects(false);
            conn.setUseCaches(false);
            conn.setConnectTimeout(4000);
            conn.setReadTimeout(apk ? 12000 : 5000);
            conn.setRequestProperty("Accept-Encoding", "identity");
            active = conn;
            ensureActive();
            if (conn.getResponseCode() != HttpURLConnection.HTTP_OK)
                throw new Failure("电脑未提供更新，请检查电脑端的更新服务。");
            long length = conn.getContentLengthLong();
            if (length > limit || (apk && length >= 0 && length != limit))
                throw new Failure(apk ? BAD_APK : BAD_RELEASE);
            try (InputStream input = conn.getInputStream()) {
                byte[] buffer = new byte[apk ? 65536 : 2048];
                int last = -1;
                while (true) {
                    ensureActive();
                    if (total == limit && length == limit) break;
                    int count = input.read(buffer, 0, (int) Math.min(buffer.length, limit - total + 1));
                    if (SystemClock.elapsedRealtime() > deadline) throw new SocketTimeoutException();
                    if (count < 0) break;
                    total += count;
                    if (total > limit) throw new Failure(apk ? BAD_APK : BAD_RELEASE);
                    try {
                        out.write(buffer, 0, count);
                    } catch (IOException e) {
                        throw new Failure("无法保存更新文件，请检查手机存储空间。");
                    }
                    if (apk && progress != null) {
                        int percent = (int) Math.min(99, total * 100 / limit);
                        if (percent != last) {
                            last = percent;
                            progress.onProgress(percent);
                        }
                    }
                }
                if (apk && total != limit) throw new Failure(BAD_APK);
            }
        } catch (Failure e) {
            throw e;
        } catch (IOException | RuntimeException e) {
            ensureActive();
            android.util.Log.w("HomeUpdate", "Transfer failed at " + total + " / " + limit + ": " + e.getClass().getSimpleName());
            if (apk && total > 0 && total < limit && (e instanceof ProtocolException
                    || e instanceof SocketException || e instanceof SocketTimeoutException))
                throw new InterruptedTransfer();
            if (e instanceof SocketTimeoutException) throw new Failure("电脑更新服务响应超时，请稍后重试。");
            throw new Failure("更新传输中断，请检查家庭 Wi-Fi 和电脑端更新服务。");
        } finally {
            active = null;
            if (conn != null) conn.disconnect();
        }
    }

    public synchronized void verifyApk(File file, Release release) throws IOException {
        byte[] installedSigner = authenticate(release, true);
        try {
            if (file == null || !file.isFile() || !file.getName().endsWith(".apk")
                    || file.length() != release.size) throw new Failure(BAD_APK);
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            try (InputStream input = new FileInputStream(file)) {
                byte[] block = new byte[65536];
                long total = 0;
                int size;
                while ((size = input.read(block)) != -1) {
                    ensureActive();
                    total += size;
                    if (total > release.size) throw new Failure(BAD_APK);
                    digest.update(block, 0, size);
                }
                if (total != release.size) throw new Failure(BAD_APK);
            }
            byte[] hash = digest.digest();
            for (int i = 0; i < hash.length; ++i) {
                if ((hash[i] & 255) != Integer.parseInt(release.sha256.substring(i * 2, i * 2 + 2), 16))
                    throw new Failure(BAD_APK);
            }
            ensureActive();
            PackageInfo apk = context.getPackageManager().getPackageArchiveInfo(
                    file.getAbsolutePath(), PackageManager.GET_SIGNING_CERTIFICATES);
            if (apk == null) throw new Failure("系统无法读取安装包信息，请重新检查更新。");
            if (!PACKAGE.equals(apk.packageName)
                    || apk.getLongVersionCode() != release.versionCode
                    || !release.versionName.equals(apk.versionName)) throw new Failure(BAD_APK);
            if (!MessageDigest.isEqual(installedSigner, signer(apk))) throw new Failure(BAD_SIGNER);
            ensureActive();
        } catch (Failure e) {
            throw e;
        } catch (IOException | GeneralSecurityException | RuntimeException e) {
            ensureActive();
            android.util.Log.w("HomeUpdate", "Verification failed: " + e.getClass().getSimpleName());
            throw new Failure("无法读取并验证安装包，请重新检查更新。");
        }
    }
}
