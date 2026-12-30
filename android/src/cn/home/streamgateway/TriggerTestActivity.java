package cn.home.streamgateway;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.graphics.Insets;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.provider.Settings;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;

import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Local Bluetooth check only. No stream, pairing or PC connection required. */
public final class TriggerTestActivity extends Activity {
    private static final int WHITE = 0xfff7f8ff, SOFT = 0xffb7c6df, MINT = 0xff6af0d7;
    private static final int FILL = -1, WRAP = -2, REQUEST = 81;
    // Even across rotation or a fast reopen, a previous release precedes the next effect.
    private static final ExecutorService WORKER = Executors.newSingleThreadExecutor();
    private final Handler main = new Handler(Looper.getMainLooper());
    private Button left, right, both, stop, permission;
    private TextView state, detail;
    private ProgressBar timer;
    private TriggerPulse pulse;
    private boolean resumed, stopping, denied;
    private long deadline;

    @Override protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        getWindow().setDecorFitsSystemWindows(false);
        layout();
        if (Build.VERSION.SDK_INT >= 31 && saved == null && !granted()) requestBluetooth();
    }

    private boolean granted() {
        return Build.VERSION.SDK_INT >= 31 &&
                checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) == PackageManager.PERMISSION_GRANTED;
    }

    private void requestBluetooth() {
        requestPermissions(new String[]{Manifest.permission.BLUETOOTH_CONNECT}, REQUEST);
    }

    @Override public void onRequestPermissionsResult(int code, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(code, permissions, results);
        if (code != REQUEST) return;
        denied = !granted();
        ready();
    }

    @Override protected void onResume() {
        super.onResume();
        resumed = true;
        if (pulse == null) ready();
    }

    @Override protected void onPause() {
        resumed = false;
        cancelTest();
        super.onPause();
    }

    private void ready() {
        permission.setVisibility(View.GONE);
        if (Build.VERSION.SDK_INT < 31) {
            status("系统版本较低", "蓝牙扳机测试需要 Android 12 或更高版本。常规串流仍可使用。", false);
        } else if (!granted()) {
            boolean settings = denied && !shouldShowRequestPermissionRationale(Manifest.permission.BLUETOOTH_CONNECT);
            status("需要附近设备权限", "仅用于向已连接的 DualSense 发送测试指令。不会搜索或配对新设备。", false);
            permission.setText(settings ? "前往应用权限设置" : "允许访问附近设备");
            permission.setOnClickListener(v -> {
                if (settings) startActivity(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                        Uri.fromParts("package", getPackageName(), null)));
                else requestBluetooth();
            });
            permission.setVisibility(View.VISIBLE);
        } else {
            status("准备测试", "点选下方测试，再慢慢按下对应扳机。", false);
        }
        buttons();
    }

    private void status(String title, String text, boolean failure) {
        state.setTextColor(failure ? 0xffffbd94 : MINT);
        state.setText(title);
        detail.setText(text);
    }

    private void buttons() {
        boolean idle = pulse == null;
        boolean allowed = granted();
        for (Button b : new Button[]{left, right, both}) {
            b.setEnabled(idle && allowed);
            b.setAlpha(b.isEnabled() ? 1f : .48f);
        }
        stop.setEnabled(allowed && !stopping);
        stop.setAlpha(stop.isEnabled() ? 1f : .48f);
        stop.setText(stopping ? "正在解除…" : idle ? "解除两侧阻力" : "立即停止并解除");
    }

    private final Runnable tick = new Runnable() {
        @Override public void run() {
            long remaining = Math.max(0, deadline - SystemClock.elapsedRealtime());
            timer.setProgress((int) remaining);
            if (remaining > 0) main.postDelayed(this, 50);
        }
    };

    private void cancelTest() {
        if (pulse == null) return;
        stopping = true;
        main.removeCallbacks(tick);
        pulse.stop();
        buttons();
    }

    private void test(int mode) {
        if (!resumed || pulse != null) return;
        if (!granted()) {
            ready();
            return;
        }
        TriggerPulse current = new TriggerPulse();
        pulse = current;
        stopping = mode == DualSenseReport.OFF;
        buttons();
        status("正在检查蓝牙连接", "请保持手柄与手机连接。", false);
        DualSenseBluetooth pad = new DualSenseBluetooth(getApplicationContext());
        WORKER.execute(() -> current.run(pad, mode, new TriggerPulse.Listener() {
            @Override public void started(String name) {
                long end = SystemClock.elapsedRealtime() + TriggerPulse.DURATION_MS;
                main.post(() -> {
                    if (!resumed || isDestroyed() || stopping || pulse != current) return;
                    String effect = mode == DualSenseReport.LEFT ? "左侧 L2 阻力"
                            : mode == DualSenseReport.RIGHT ? "右侧 R2 阻力" : "双侧卡点";
                    status(name + "  ·  " + effect, "指令已发送。请现在轻按扳机，4 秒后自动解除。", false);
                    deadline = end;
                    tick.run();
                });
            }

            @Override public void finished(String error) {
                main.post(() -> {
                    if (isDestroyed() || pulse != current) return;
                    main.removeCallbacks(tick);
                    timer.setProgress(0);
                    pulse = null;
                    boolean cancelled = stopping;
                    stopping = false;
                    if (!granted()) {
                        ready();
                        return;
                    }
                    buttons();
                    if (error != null) status("未完成测试", error, true);
                    else if (cancelled && mode != DualSenseReport.OFF)
                        status("测试已停止", "如仍有阻力，可再次点「解除两侧阻力」。", false);
                    else status("已发送解除指令", "以扳机手感为准。若仍有阻力，请断开手柄蓝牙再重连。", false);
                });
            }
        }));
    }

    private void layout() {
        ScrollView scroll = new ScrollView(this);
        scroll.setOnApplyWindowInsetsListener((view, insets) -> {
            Insets b = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
            view.setPadding(b.left, b.top, b.right, b.bottom);
            return insets;
        });
        LinearLayout body = column();
        body.setPadding(dp(22), dp(12), dp(22), dp(24));
        scroll.addView(body, new FrameLayout.LayoutParams(
                getResources().getConfiguration().screenWidthDp > 500 ? dp(500) : FILL, WRAP, Gravity.CENTER_HORIZONTAL));
        Button back = button("‹   返回首页", false, v -> finish());
        back.setBackgroundColor(0);
        back.setTextColor(MINT);
        back.setGravity(Gravity.START | Gravity.CENTER_VERTICAL);
        back.setPadding(0, 0, dp(14), 0);
        body.addView(back);
        TextView title = label("蓝牙扳机测试", 28, WHITE);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        add(body, title, 12);
        add(body, label("用手机蓝牙连接一只 DualSense 手柄。\n无需启动游戏或连接电脑。", 15, SOFT), 8);
        LinearLayout panel = column();
        panel.setBackground(shape(0xff1b2541));
        panel.setPadding(dp(18), dp(16), dp(18), dp(16));
        state = label("", 17, MINT);
        state.setTypeface(Typeface.DEFAULT_BOLD);
        state.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        detail = label("", 15, WHITE);
        detail.setMinLines(2);
        add(panel, state, 0);
        add(panel, detail, 7);
        timer = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        timer.setMax(TriggerPulse.DURATION_MS);
        timer.setProgressTintList(ColorStateList.valueOf(MINT));
        add(panel, timer, 6);
        permission = button("", true, null);
        add(panel, permission, 6);
        add(body, panel, 22);
        LinearLayout pair = new LinearLayout(this);
        left = button("L2  左侧阻力", true, v -> test(DualSenseReport.LEFT));
        right = button("R2  右侧阻力", true, v -> test(DualSenseReport.RIGHT));
        pair.addView(left, new LinearLayout.LayoutParams(0, FILL, 1));
        LinearLayout.LayoutParams half = new LinearLayout.LayoutParams(0, FILL, 1);
        half.setMarginStart(dp(10));
        pair.addView(right, half);
        add(body, pair, 20);
        both = button("L2 + R2  双侧卡点", false, v -> test(DualSenseReport.BOTH));
        add(body, both, 10);
        stop = button("解除两侧阻力", false, v -> {
            if (pulse != null) cancelTest();
            else test(DualSenseReport.OFF);
        });
        stop.setTextColor(0xffffcdad);
        add(body, stop, 10);
        add(body, label("每次持续 4 秒。离开此页时会发送解除指令。\n请留意扳机按下时的阻力，普通震动不算。", 13, SOFT), 16);
        setContentView(scroll);
    }

    private int dp(int n) { return Math.round(n * getResources().getDisplayMetrics().density); }

    private LinearLayout column() {
        LinearLayout view = new LinearLayout(this);
        view.setOrientation(LinearLayout.VERTICAL);
        return view;
    }

    private void add(LinearLayout parent, View child, int gap) {
        LinearLayout.LayoutParams size = new LinearLayout.LayoutParams(FILL, WRAP);
        size.topMargin = dp(gap);
        parent.addView(child, size);
    }

    private TextView label(String text, int size, int color) {
        TextView view = new TextView(this);
        view.setText(text);
        view.setTextSize(size);
        view.setTextColor(color);
        view.setLineSpacing(dp(2), 1);
        return view;
    }

    private GradientDrawable shape(int color) {
        GradientDrawable shape = new GradientDrawable();
        shape.setCornerRadius(dp(16));
        shape.setColor(color);
        return shape;
    }

    private Button button(String text, boolean primary, View.OnClickListener action) {
        Button button = new Button(this);
        button.setAllCaps(false);
        button.setText(text);
        button.setTextColor(primary ? 0xff0d2431 : WHITE);
        button.setTextSize(15);
        button.setMinHeight(dp(52));
        button.setPadding(dp(8), dp(8), dp(8), dp(8));
        button.setTypeface(Typeface.DEFAULT_BOLD);
        button.setBackground(new RippleDrawable(ColorStateList.valueOf(0x448399ff),
                shape(primary ? MINT : 0xff2c395c), null));
        button.setOnClickListener(action);
        return button;
    }
}
