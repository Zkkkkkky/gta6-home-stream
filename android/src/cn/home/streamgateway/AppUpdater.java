package cn.home.streamgateway;

import android.app.AlertDialog;
import android.app.ProgressDialog;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import java.io.File;
import java.io.IOException;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Checks at launcher entry. Never polls or opens a dialog over a game or PIN. */
final class AppUpdater {
    private static final int PERMISSION = 921, INSTALL = 922;
    private final MainActivity ui;
    private final SharedPreferences prefs;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final int current;
    final String version;
    private UpdateClient client;
    private UpdateClient.Release next;
    private AlertDialog dialog;
    private Runnable deferred;
    private boolean passive, resumed, destroyed;
    private int resultPending;

    AppUpdater(MainActivity ui) {
        this.ui = ui;
        prefs = ui.getSharedPreferences("home_update", 0);
        try {
            PackageInfo info = ui.getPackageManager().getPackageInfo(ui.getPackageName(), 0);
            current = info.versionCode;
            version = info.versionName;
        } catch (PackageManager.NameNotFoundException impossible) {
            throw new IllegalStateException(impossible);
        }
        if (prefs.getInt("download", 0) <= current) {
            new File(ui.getCacheDir(), "updates/update.apk").delete();
            prefs.edit().remove("download").apply();
        }
    }

    boolean active() { return client != null; }
    void pause() { resumed = false; }
    void resume() {
        resumed = true;
        Runnable action = deferred;
        deferred = null;
        if (action != null) action.run();
    }
    void destroy() {
        destroyed = true;
        reset();
        worker.shutdownNow();
    }
    private void dismiss() {
        if (dialog != null) dialog.dismiss();
        dialog = null;
    }
    private void reset() {
        if (client != null) client.cancel();
        client = null;
        next = null;
        passive = false;
        resultPending = 0;
        deferred = null;
        main.removeCallbacksAndMessages(null);
        dismiss();
    }
    void interruptCheck() { if (passive) reset(); }

    private void done(boolean continueLaunch) {
        reset();
        if (!destroyed) ui.updateFinished(continueLaunch);
    }
    private void deliver(UpdateClient owner, Runnable result) {
        main.post(() -> {
            if (destroyed || owner != client || ui.isFinishing()) return;
            if (!resumed) deferred = result;
            else result.run();
        });
    }
    private void message(String title, String detail) {
        dismiss();
        dialog = new AlertDialog.Builder(ui).setTitle(title).setMessage(detail)
                .setPositiveButton("知道了", (d,w) -> done(false))
                .setOnCancelListener(d -> done(false)).show();
    }
    private String failure(Exception problem, String fallback) {
        // Only show UpdateClient's own messages. Never surface raw OS or network errors.
        if (problem instanceof UpdateClient.Failure) return problem.getMessage();
        android.util.Log.w("HomeUpdate", "Update failed: " + problem.getClass().getSimpleName());
        return fallback;
    }
    private ProgressDialog progress(String title, boolean bar) {
        dismiss();
        ProgressDialog view = new ProgressDialog(ui);
        view.setTitle(title);
        view.setIndeterminate(!bar);
        if (bar) {
            view.setProgressStyle(ProgressDialog.STYLE_HORIZONTAL);
            view.setMax(100);
            view.setProgressNumberFormat(null);
        } else view.setMessage("请稍候…");
        view.setButton(AlertDialog.BUTTON_NEGATIVE, "取消", (d,w) -> done(false));
        view.setOnCancelListener(d -> done(false));
        view.setCanceledOnTouchOutside(false);
        view.show();
        dialog = view;
        return view;
    }

    void check(String address, boolean automatic) {
        interruptCheck();
        if (active() || destroyed) return;
        UpdateClient owner = new UpdateClient(ui, address);
        client = owner;
        passive = automatic;
        if (automatic) {
            // Don't make auto-connect wait when the home PC is offline.
            main.postDelayed(() -> {
                if (client == owner && passive) done(true);
            }, 1400);
        } else progress("正在检查更新", false);
        worker.execute(() -> {
            try {
                UpdateClient.Release release = owner.check();
                deliver(owner, () -> checked(release, automatic));
            } catch (IOException | RuntimeException ex) {
                deliver(owner, () -> {
                    if (automatic) done(true);
                    else message("无法检查更新", failure(ex, "请确认家庭 Wi-Fi 和电脑地址正确，打开电脑上的「GTA6 家庭串流」后重试。"));
                });
            }
        });
    }

    private void checked(UpdateClient.Release release, boolean automatic) {
        passive = false;
        if (release.versionCode <= current) {
            if (automatic) done(true);
            else message("已是最新版本", "当前版本 " + version + "。家庭电脑上没有更新的版本。");
            return;
        }
        if (automatic && prefs.getInt("deferred", 0) == release.versionCode
                && prefs.getLong("until", 0) > System.currentTimeMillis()) {
            done(true);
            return;
        }
        next = release;
        dismiss();
        String size = String.format(Locale.CHINA, "%.1f MB", release.size / 1048576.0);
        String detail = "当前版本 " + version + "  ·  " + size
                + "\n\n从家庭电脑下载并验证安装包。安装时请在系统窗口确认，已有配对和设置会保留。";
        dialog = new AlertDialog.Builder(ui).setTitle("发现新版本 " + release.versionName)
                .setMessage(detail)
                .setPositiveButton("下载并安装", (d,w) -> download())
                .setNegativeButton("稍后再说", (d,w) -> later())
                .setOnCancelListener(d -> later()).show();
    }

    private void later() {
        prefs.edit().putInt("deferred", next.versionCode)
                .putLong("until", System.currentTimeMillis() + 86400000L).apply();
        done(true);
    }
    private void download() {
        UpdateClient owner = client;
        UpdateClient.Release release = next;
        ProgressDialog view = progress("正在下载 " + release.versionName, true);
        worker.execute(() -> {
            try {
                File file = owner.download(release, percent -> main.post(() -> {
                    if (owner == client && dialog == view) {
                        view.setProgress(percent);
                        if (percent >= 100) view.setTitle("正在验证安装包");
                    }
                }));
                deliver(owner, () -> {
                    prefs.edit().putInt("download", release.versionCode).apply();
                    install(file, false);
                });
            } catch (IOException | RuntimeException e) {
                deliver(owner, () -> message("更新未完成", failure(e, "下载中断或安装包校验未通过，请稍后重新检查更新。") + "当前版本仍可使用。"));
            }
        });
    }

    private void install(File file, boolean fromSettings) {
        dismiss();
        if (!ui.getPackageManager().canRequestPackageInstalls()) {
            if (fromSettings) {
                message("尚未允许安装", "当前版本仍可使用。需要更新时请再点「检查更新」。");
                return;
            }
            dialog = new AlertDialog.Builder(ui).setTitle("允许安装此更新")
                    .setMessage("已核对安装包和签名。请在系统设置中允许「GTA6 家庭串流」安装应用，然后返回这里继续。")
                    .setPositiveButton("去设置", (d,w) -> launch(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                            Uri.parse("package:" + ui.getPackageName())), PERMISSION))
                    .setNegativeButton("取消", (d,w) -> done(false))
                    .setOnCancelListener(d -> done(false)).show();
            return;
        }
        if (fromSettings) {
            // The app was not in front while the user chose a system setting.
            UpdateClient owner = client;
            UpdateClient.Release release = next;
            progress("正在确认安装包", false);
            worker.execute(() -> {
                try {
                    owner.verifyApk(file, release);
                    deliver(owner, this::installVerified);
                } catch (IOException | RuntimeException e) {
                    deliver(owner, () -> message("无法安装", "安装包已失效，请重新检查更新。"));
                }
            });
        } else installVerified();
    }

    private void installVerified() {
        dismiss();
        Intent intent = new Intent(Intent.ACTION_VIEW)
                .setDataAndType(UpdateProvider.URI, UpdateProvider.TYPE)
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                .putExtra(Intent.EXTRA_RETURN_RESULT, true);
        launch(intent, INSTALL);
    }
    private void launch(Intent intent, int request) {
        try {
            resultPending = request;
            ui.startActivityForResult(intent, request);
        } catch (RuntimeException error) {
            resultPending = 0;
            message("系统未能打开安装窗口", "请检查手机是否允许从本应用安装更新。当前版本仍可使用。");
        }
    }
    boolean result(int request, int status) {
        if (!active() || resultPending != request || request == 0) return false;
        resultPending = 0;
        if (request == PERMISSION) {
            deliver(client, () -> install(new File(ui.getCacheDir(), "updates/update.apk"), true));
        } else {
            ui.revokeUriPermission(UpdateProvider.URI, Intent.FLAG_GRANT_READ_URI_PERMISSION);
            done(false);
        }
        return true;
    }
}
