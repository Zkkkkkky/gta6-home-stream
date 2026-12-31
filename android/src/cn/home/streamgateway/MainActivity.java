package cn.home.streamgateway;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.res.ColorStateList;
import android.content.res.Configuration;
import android.graphics.Insets;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.preference.PreferenceManager;
import android.text.InputType;
import android.view.Gravity;
import android.view.InputDevice;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;

import com.limelight.HomeRenderer;
import com.limelight.BuildConfig;
import com.limelight.HomeStream;
import com.limelight.RemoteRecovery;
import com.limelight.StreamResolution;
import com.limelight.R;
import com.limelight.preferences.StreamSettings;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;

/** All pairing, video, audio and input stay in this application. */
public final class MainActivity extends Activity implements HomeStream.Listener {
    private static final int WHITE = 0xfff7f8ff, SOFT = 0xffb7c6df, MINT = 0xff6af0d7;
    private static final int FILL = -1, WRAP = -2, PLAY = 901;
    private static final String DEFAULT_ADDRESS = "192.168.1.52";
    private static final String OVERLAY = "checkbox_show_onscreen_controls";
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final Runnable start = this::begin;
    private HomeStream home;
    private AppUpdater updates;
    private boolean checkPending;
    private SharedPreferences options;
    // A play request belongs to a button press. Never restore it with the activity.
    private enum Action { IDLE, PAIR, CHECK, PLAY, RETRY }
    private final RemoteRecovery recovery = new RemoteRecovery();
    private int sessionResolution, sessionMetrics = -1;
    private Action action = Action.IDLE;
    private boolean foreground, busy;
    private String status, pin;
    private long reconnectAfter;
    private AlertDialog cancelPrompt;
    private Button connect, edit, settings, updateButton, triggerTest;
    private Button localMode, remoteMode, remoteTest;
    private Switch saver, adaptive, stats;
    private TextView remoteHelp;
    private TextView message, code, caption, profile, headingLabel;

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().setDecorFitsSystemWindows(false);
        home = new HomeStream(this, this);
        updates = new AppUpdater(this);
        checkPending = state == null;
        HomeRenderer.prepare(this, null);
        options = getSharedPreferences("gateway_v2", MODE_PRIVATE);
        // Keep old shortcut preferences separate. The integrated client owns its own identity.
        SharedPreferences p = PreferenceManager.getDefaultSharedPreferences(this);
        if (!p.getBoolean("home_initialized", false)) {
            p.edit().putBoolean("home_initialized", true)
                    .putString("list_resolution", "1920x1080").putString("list_fps", "60")
                    .putInt("seekbar_bitrate_kbps", 15000).apply();
        }
        updateControls();
        layout();
    }

    private boolean controllerPresent() {
        for (int id : InputDevice.getDeviceIds()) {
            InputDevice pad = InputDevice.getDevice(id);
            if (pad != null && !pad.isVirtual() && pad.supportsSource(InputDevice.SOURCE_JOYSTICK)
                    && pad.supportsSource(InputDevice.SOURCE_GAMEPAD)) return true;
        }
        return false;
    }

    // Keep manual changes made on the full settings screen until the user restores automatic mode.
    private void updateControls() {
        SharedPreferences p = PreferenceManager.getDefaultSharedPreferences(this);
        boolean last = p.getBoolean("home_last_overlay", true);
        boolean shown = p.getBoolean(OVERLAY, last);
        int mode = p.getInt("home_controls", 0);
        if (p.contains("home_last_overlay") && shown != last) mode = shown ? 1 : 2;
        shown = mode == 0 ? !controllerPresent() : mode == 1;
        p.edit().putInt("home_controls", mode).putBoolean(OVERLAY, shown)
                .putBoolean("home_last_overlay", shown).apply();
    }

    private void chooseControls() {
        cancel();
        SharedPreferences p = PreferenceManager.getDefaultSharedPreferences(this);
        String[] choices = {"自动 · 接入手柄时隐藏", "始终显示", "始终隐藏"};
        new AlertDialog.Builder(this).setTitle("屏幕按键")
                .setSingleChoiceItems(choices, p.getInt("home_controls", 0), (d, mode) -> {
                    p.edit().putInt("home_controls", mode).apply();
                    updateControls();
                    refresh();
                    d.dismiss();
                }).setNegativeButton("取消", null).show();
    }

    private boolean remote() { return options.getBoolean("useRemote", false); }
    private String remoteAddress() { return options.getString("remoteAddress", BuildConfig.REMOTE_HOST); }
    private String address() {
        return remote() ? remoteAddress() : options.getString("address", DEFAULT_ADDRESS);
    }

    @Override public void onConfigurationChanged(Configuration config) {
        super.onConfigurationChanged(config);
        layout();
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        if (!Intent.ACTION_MAIN.equals(intent.getAction())) return;
        if (action == Action.PLAY || action == Action.RETRY) cancel();
        if (!busy && !updates.active()) {
            checkPending = true;
            checkForUpdates();
        }
    }

    @Override protected void onResume() {
        super.onResume();
        foreground = true;
        updates.resume();
        updateControls();
        refresh();
        checkForUpdates();
    }

    private void checkForUpdates() {
        if (!foreground || busy || !checkPending || updates.active()) return;
        checkPending = false;
        if (!remote()) updates.check(address(), true);
    }

    void updateFinished(boolean ignored) {
        if (foreground && !isFinishing()) refresh();
    }

    private void begin() {
        if (action != Action.PAIR && action != Action.PLAY && action != Action.RETRY) return;
        if (!foreground || isFinishing()) {
            cancel();
            return;
        }
        busy = true;
        pin = null;
        long remaining = reconnectAfter - SystemClock.elapsedRealtime();
        if (remaining > 0) {
            status = "正在等电脑释放上次的配对请求…";
            refresh();
            handler.removeCallbacks(start);
            handler.postDelayed(start, remaining);
            return;
        }
        status = remote() ? "正在通过 Tailscale 连接…" : "正在连接家中电脑…";
        refresh();
        if (action == Action.RETRY) {
            if (remote() && recovery.expired(SystemClock.elapsedRealtime())) {
                onError("恢复超时。请检查专网连接后点「开始游戏」。");
                return;
            }
            home.recover(address());
        } else home.connect(address());
    }

    private void cancel() {
        updates.interruptCheck();
        if (pin != null) reconnectAfter = SystemClock.elapsedRealtime() + 7000;
        handler.removeCallbacks(start);
        home.cancel();
        recovery.reset();
        sessionResolution = 0;
        sessionMetrics = -1;
        action = Action.IDLE;
        busy = false;
        pin = status = null;
        refresh();
    }

    private void pressConnect() {
        if (!busy) {
            if (!foreground || isFinishing()) return;
            updates.interruptCheck();
            if (updates.active()) return;
            if (!home.hasPairing() && remote()) {
                selectMode(false);
                onStatus("请连接家中 Wi-Fi，再点「配对电脑」。");
                return;
            }
            action = home.hasPairing() ? Action.PLAY : Action.PAIR;
            recovery.reset();
            sessionResolution = 0;
            sessionMetrics = -1;
            begin();
        } else if (pin == null) {
            cancel();
        } else if (cancelPrompt == null) {
            // A second tap while the button moves must not invalidate the displayed code.
            cancelPrompt = new AlertDialog.Builder(this)
                    .setTitle("取消本次配对？")
                    .setMessage("继续配对时，请在电脑的「GTA6 家庭串流」面板输入手机上的四位码。")
                    .setNegativeButton("继续等待", null)
                    .setPositiveButton("取消配对", (d,w) -> { if (busy && pin != null) cancel(); })
                    .setOnDismissListener(d -> cancelPrompt = null).show();
        }
    }

    @Override protected void onPause() {
        foreground = false;
        updates.pause();
        super.onPause();
    }

    @Override protected void onStop() {
        // Switching apps to check Wi-Fi or launch the PC panel should not invalidate a PIN.
        if (busy && (pin == null || isFinishing())) cancel();
        super.onStop();
    }

    @Override protected void onDestroy() {
        updates.destroy();
        handler.removeCallbacks(start);
        home.cancel();
        if (cancelPrompt != null) cancelPrompt.dismiss();
        super.onDestroy();
    }

    @Override public void onStatus(String text) {
        if (cancelPrompt != null) cancelPrompt.dismiss();
        status = text;
        pin = null;
        refresh();
    }

    @Override public void onPin(String value) {
        // A stale authorization may require a fresh LAN PIN even after a Play tap.
        action = Action.PAIR;
        pin = value;
        status = "请在 4 分钟内打开电脑上的「GTA6 家庭串流」，输入上方四位码并点「确认配对」。";
        refresh();
    }

    @Override public void onError(String text) {
        if (pin != null) reconnectAfter = SystemClock.elapsedRealtime() + 7000;
        busy = false;
        action = Action.IDLE;
        onStatus(text);
    }

    @Override public void onTransient(String text) {
        if (action == Action.RETRY && remote() && foreground && !isFinishing())
            scheduleRecovery(0, 0, false, text);
        else onError(text);
    }

    private void scheduleRecovery(long played, int cap, boolean lower, String failure) {
        int delay = recovery.retry(SystemClock.elapsedRealtime(), played, cap, lower);
        if (delay < 0) {
            onError(failure + " 已停止自动重连，请点「开始游戏」接回。");
            return;
        }
        action = Action.RETRY;
        busy = true;
        String reason = lower ? "网络持续拥堵，降至 " + cap + " kbps。" : "异地连接中断。";
        onStatus(reason + (delay + 999) / 1000 + " 秒后接回游戏（第 " + recovery.attempts() + "/4 次）。");
        handler.removeCallbacks(start);
        handler.postDelayed(start, delay);
    }

    @Override public void onChecked(String text) {
        busy = false;
        action = Action.IDLE;
        onStatus(text);
    }

    @Override public void onReady(Intent stream) {
        if (!busy || (action != Action.PLAY && action != Action.RETRY) || !foreground || isFinishing()) {
            cancel();
            return;
        }
        if (action == Action.RETRY && remote() && recovery.expired(SystemClock.elapsedRealtime())) {
            onError("自动重连已超时，请点「开始游戏」接回。");
            return;
        }
        busy = false;
        updateControls();
        onStatus("正在打开 GTA6…");
        stream.putExtra("homeRetry", action == Action.PLAY);
        stream.putExtra("homeResumeOnly", action == Action.RETRY);
        boolean saving = remote() && options.getBoolean("remoteSaver", true);
        if (!StreamResolution.allowed(sessionResolution, saving)) sessionResolution = 0;
        stream.putExtra("homeResolution", sessionResolution);
        stream.putExtra("homeMetrics", sessionMetrics);
        stream.putExtra("remoteDataSaver", saving);
        if (remote()) {
            stream.putExtra("remoteAdaptive", options.getBoolean("remoteAdaptive", true));
            stream.putExtra("remoteStats", options.getBoolean("remoteStats", true));
            stream.putExtra("remoteCap", recovery.cap());
            stream.putExtra("remoteAllowChangeAt", recovery.allowChangeAt());
        }
        startActivityForResult(stream, PLAY);
    }

    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (updates.result(request, result)) return;
        if (request == PLAY) {
            // Only an active play request may start recovery. Ignore stale Activity results.
            if (busy || (action != Action.PLAY && action != Action.RETRY)) return;
            if (data != null) {
                int metrics = data.getIntExtra("homeMetrics", sessionMetrics);
                if (metrics >= -1 && metrics <= 2) sessionMetrics = metrics;
            }
            if (result == StreamResolution.CHANGE && data != null && !isFinishing()) {
                int height = data.getIntExtra("homeResolution", -1);
                if (height == sessionResolution || !StreamResolution.allowed(height,
                        remote() && options.getBoolean("remoteSaver", true))) {
                    onError("分辨率选择无效。请点「开始游戏」接回。");
                    return;
                }
                sessionResolution = height;
                // A resolution change must not replace a lower adaptive cap with
                // the configured bitrate, or turn a resume into a new launch.
                int delay = remote() ? recovery.beginResolutionChange(SystemClock.elapsedRealtime()) : 1800;
                action = Action.RETRY;
                busy = true;
                onStatus("正在切换至" + (height == 0 ? "自动分辨率" : " " + height + "p") + "，稍后接回游戏…");
                handler.removeCallbacks(start);
                handler.postDelayed(start, delay);
            } else if (remote() && data != null && !isFinishing()
                    && (result == RemoteRecovery.LOST || result == RemoteRecovery.ADAPT)) {
                scheduleRecovery(data.getLongExtra("remotePlayed", 0), data.getIntExtra("remoteCap", 0),
                        result == RemoteRecovery.ADAPT, "异地串流中断。");
            } else if (action == Action.PLAY && result == RESULT_FIRST_USER && !isFinishing()) {
                action = Action.RETRY;
                busy = true;
                status = "连接暂时中断，12 秒后重试一次…";
                handler.postDelayed(start, 12000);
            } else {
                action = Action.IDLE;
                busy = false;
                status = null;
                sessionResolution = 0;
                sessionMetrics = -1;
            }
        }
    }

    private void refresh() {
        boolean paired = home.hasPairing();
        boolean away = remote();
        headingLabel.setText(away ? "异地串流" : "家庭串流");
        localMode.setSelected(!away);
        remoteMode.setSelected(away);
        localMode.setTextColor(away ? SOFT : 0xff0d2431);
        remoteMode.setTextColor(away ? 0xff0d2431 : SOFT);
        localMode.setBackground(shape(away ? 0xff2c395c : MINT, 12));
        remoteMode.setBackground(shape(away ? MINT : 0xff2c395c, 12));
        saver.setVisibility(away ? View.VISIBLE : View.GONE);
        adaptive.setVisibility(away ? View.VISIBLE : View.GONE);
        stats.setVisibility(away ? View.VISIBLE : View.GONE);
        remoteHelp.setVisibility(away ? View.VISIBLE : View.GONE);
        remoteHelp.setText(adaptive.isChecked()
                ? "持续拥堵时会短暂重连以降低码率。断线只接回原游戏。"
                : "断线会尝试接回原游戏，码率按当前设置。");
        remoteTest.setVisibility(away ? View.VISIBLE : View.GONE);
        remoteTest.setEnabled(!busy);
        remoteTest.setAlpha(busy ? 0.55f : 1f);
        triggerTest.setEnabled(!busy);
        triggerTest.setAlpha(busy ? 0.55f : 1f);
        String text = status != null ? status : away
                ? "打开两端的 Tailscale，确认电脑已允许这台手机。使用移动网络会消耗流量。"
                : paired
                ? "点「开始游戏」启动游戏或继续上次的进度。"
                : "手机连接家中 Wi-Fi 后，点「配对电脑」获取配对码。";
        message.setText(text);
        caption.setText(pin != null ? "电脑配对码" : busy ? "正在连接" : away ? "异地电脑" : paired ? "已配对" : "首次连接");
        code.setVisibility(pin == null ? View.GONE : View.VISIBLE);
        code.setText(pin == null ? "" : pin);
        if (pin != null) getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        else getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        edit.setText((address().isEmpty() ? "设置地址" : address()) + "    ›");
        updateButton.setEnabled(!busy);
        updateButton.setAlpha(busy ? 0.55f : 1f);
        connect.setText(pin != null ? "取消配对" : busy ? "取消连接" : paired ? "开始游戏" : "配对电脑");
        SharedPreferences p = PreferenceManager.getDefaultSharedPreferences(this);
        String res = p.getString("list_resolution", "1280x720");
        String quality = away && saver.isChecked() ? "最高 720p / 60 帧" :
                res.substring(res.lastIndexOf('x') + 1) + "p   /   " + p.getString("list_fps", "60") + " 帧";
        profile.setText(quality + "   /   " +
                (p.getBoolean(OVERLAY, true) ? "屏幕按键" : "外接手柄") + "  ›");
    }

    private void layout() {
        int width = getResources().getConfiguration().screenWidthDp;
        boolean wide = width >= 620;
        ScrollView page = new ScrollView(this);
        page.setFillViewport(true);
        page.setOnApplyWindowInsetsListener((view, insets) -> {
            Insets p = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
            view.setPadding(p.left, p.top, p.right, p.bottom);
            return insets;
        });
        FrameLayout center = new FrameLayout(this);
        page.addView(center, new ScrollView.LayoutParams(FILL, WRAP));
        LinearLayout body = stack();
        if (wide) body.setOrientation(LinearLayout.HORIZONTAL);
        body.setGravity(Gravity.CENTER_VERTICAL);
        center.addView(body, new FrameLayout.LayoutParams(width > (wide ? 900 : 470)
                ? dp(wide ? 900 : 470) : FILL, WRAP, Gravity.CENTER));
        body.setPadding(dp(22), dp(14), dp(22), dp(14));
        LinearLayout top = stack(), controls = stack();
        body.addView(top, wide ? new LinearLayout.LayoutParams(0, WRAP, 1f)
                : new LinearLayout.LayoutParams(FILL, WRAP));
        LinearLayout heading = new LinearLayout(this);
        heading.setGravity(Gravity.CENTER_VERTICAL);
        ImageView icon = new ImageView(this);
        icon.setImageResource(R.drawable.controller);
        LinearLayout.LayoutParams iconBox = new LinearLayout.LayoutParams(dp(94), dp(94));
        iconBox.leftMargin = -dp(18);
        heading.addView(icon, iconBox);
        LinearLayout title = stack();
        headingLabel = label("", 14, MINT);
        title.addView(headingLabel);
        TextView game = label("GTA6", 34, WHITE);
        game.setTypeface(Typeface.DEFAULT_BOLD);
        title.addView(game);
        heading.addView(title);
        top.addView(heading);
        LinearLayout modes = new LinearLayout(this);
        localMode = button("家中 Wi-Fi", false);
        remoteMode = button("异地 · Tailscale", false);
        localMode.setTextSize(14);
        remoteMode.setTextSize(14);
        localMode.setOnClickListener(v -> selectMode(false));
        remoteMode.setOnClickListener(v -> selectMode(true));
        modes.addView(localMode, new LinearLayout.LayoutParams(0, WRAP, 1f));
        LinearLayout.LayoutParams modeSize = new LinearLayout.LayoutParams(0, WRAP, 1f);
        modeSize.leftMargin = dp(8);
        modes.addView(remoteMode, modeSize);
        add(top, modes, 5);
        LinearLayout info = stack();
        info.setBackground(shape(0xff1b2541, 20));
        info.setPadding(dp(18), dp(16), dp(18), dp(12));
        LinearLayout row = new LinearLayout(this);
        row.setGravity(Gravity.CENTER_VERTICAL);
        caption = label("", 15, MINT);
        row.addView(caption, new LinearLayout.LayoutParams(0, WRAP, 1f));
        edit = button("", false);
        edit.setTextSize(14);
        edit.setMinWidth(0);
        edit.setMinHeight(dp(44));
        edit.setBackgroundColor(0);
        edit.setOnClickListener(v -> showAddress(remote()));
        row.addView(edit);
        info.addView(row);
        code = label("", 46, WHITE);
        code.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
        code.setGravity(Gravity.CENTER);
        code.setLetterSpacing(0.22f);
        add(info, code, 0);
        message = label("", 15, SOFT);
        message.setMinLines(2);
        add(info, message, 6);
        add(top, info, 10);
        remoteTest = button("检测异地连接", false);
        remoteTest.setTextColor(MINT);
        remoteTest.setTextSize(14);
        remoteTest.setOnClickListener(v -> {
            if (busy || !remote()) return;
            updates.interruptCheck();
            action = Action.CHECK;
            busy = true;
            onStatus("正在检测异地连接，不会启动游戏…");
            home.connect(address(), true);
        });
        add(top, remoteTest, 8);
        LinearLayout.LayoutParams controlsSize = wide ? new LinearLayout.LayoutParams(0, WRAP, 1f)
                : new LinearLayout.LayoutParams(FILL, WRAP);
        if (wide) controlsSize.leftMargin = dp(28);
        else controlsSize.topMargin = dp(22);
        body.addView(controls, controlsSize);
        connect = button("", true);
        connect.setOnClickListener(v -> pressConnect());
        add(controls, connect, 0);
        profile = label("", 13, SOFT);
        profile.setGravity(Gravity.CENTER);
        profile.setMinHeight(dp(44));
        profile.setOnClickListener(v -> chooseControls());
        add(controls, profile, 2);
        saver = new Switch(this);
        saver.setText("异地省流量   ·   最高 8 Mbps");
        saver.setTextSize(15);
        saver.setTextColor(WHITE);
        saver.setMinHeight(dp(46));
        saver.setChecked(options.getBoolean("remoteSaver", true));
        saver.setOnCheckedChangeListener((v, enabled) -> {
            options.edit().putBoolean("remoteSaver", enabled).apply();
            refresh();
        });
        add(controls, saver, 0);
        adaptive = remoteSwitch("弱网自动降码率", "remoteAdaptive");
        stats = remoteSwitch("显示帧率和网络延迟", "remoteStats");
        add(controls, adaptive, 0);
        add(controls, stats, 0);
        remoteHelp = label("", 13, SOFT);
        add(controls, remoteHelp, 3);
        settings = button("画质与手柄设置", false);
        settings.setOnClickListener(v -> {
            cancel();
            HomeRenderer.prepare(this, () -> {
                if (foreground && !isFinishing() && !isDestroyed())
                    startActivity(new Intent(this, StreamSettings.class));
            });
        });
        add(controls, settings, 7);
        triggerTest = button("PS5 蓝牙扳机测试", false);
        triggerTest.setTextColor(MINT);
        triggerTest.setOnClickListener(v -> {
            if (busy || !foreground || isFinishing()) return;
            updates.interruptCheck();
            if (!updates.active()) startActivity(new Intent(this, TriggerTestActivity.class));
        });
        add(controls, triggerTest, 8);
        LinearLayout links = new LinearLayout(this);
        updateButton = button("检查更新  ·  " + updates.version, false);
        updateButton.setBackgroundColor(0);
        updateButton.setTextColor(MINT);
        updateButton.setTextSize(13);
        updateButton.setPadding(0, 0, 0, 0);
        updateButton.setOnClickListener(v -> {
            if (busy) return;
            if (remote()) {
                new AlertDialog.Builder(this).setTitle("更新服务仅在家中可用")
                        .setMessage("回家连上 Wi-Fi 后，切换到「家中 Wi-Fi」再检查更新。")
                        .setPositiveButton("知道了", null).show();
                return;
            }
            updates.check(address(), false);
        });
        links.addView(updateButton, new LinearLayout.LayoutParams(0, WRAP, 1f));
        Button about = button("关于与开源许可", false);
        about.setBackgroundColor(0);
        about.setPadding(0, 0, 0, 0);
        about.setTextSize(13);
        about.setTextColor(SOFT);
        about.setOnClickListener(v -> showAbout());
        links.addView(about, new LinearLayout.LayoutParams(0, WRAP, 1f));
        add(controls, links, 5);
        setContentView(page);
        refresh();
    }

    private Switch remoteSwitch(String title, String key) {
        Switch toggle = new Switch(this);
        toggle.setText(title);
        toggle.setTextColor(WHITE);
        toggle.setTextSize(15);
        toggle.setMinHeight(dp(46));
        toggle.setChecked(options.getBoolean(key, true));
        toggle.setOnCheckedChangeListener((v, enabled) -> {
            options.edit().putBoolean(key, enabled).apply();
            refresh();
        });
        return toggle;
    }

    private void selectMode(boolean away) {
        if (away == remote()) return;
        if (pin != null) {
            new AlertDialog.Builder(this).setTitle("请先完成家中配对")
                    .setMessage("配对完成后就能使用异地串流。需要停止配对时请点「取消配对」。")
                    .setPositiveButton("知道了", null).show();
            return;
        }
        cancel();
        if (away && !home.hasPairing()) {
            new AlertDialog.Builder(this).setTitle("请先在家中配对")
                    .setMessage("连上家中 Wi-Fi 完成一次配对，之后可以通过 Tailscale 在外面继续玩。")
                    .setPositiveButton("知道了", null).show();
        } else if (away && !options.contains("remoteAddress")) {
            showAddress(true);
        } else {
            options.edit().putBoolean("useRemote", away).apply();
            refresh();
        }
    }

    private void showAddress(boolean away) {
        cancel();
        EditText field = new EditText(this);
        field.setSingleLine();
        field.setInputType(InputType.TYPE_CLASS_PHONE);
        field.setText(away ? remoteAddress() : options.getString("address", DEFAULT_ADDRESS));
        if (away) field.setHint("100.x.x.x");
        field.setSelectAllOnFocus(true);
        AlertDialog.Builder builder = new AlertDialog.Builder(this)
                .setTitle(away ? "异地电脑地址" : "家中电脑地址")
                .setMessage(away ? "请打开 Tailscale，核对电脑面板「异地串流」里的电脑地址。使用移动网络会消耗流量。"
                        : "请填写电脑端「GTA6 家庭串流」显示的局域网地址。")
                .setView(field).setPositiveButton("保存", null).setNegativeButton("取消", null);
        if (!away && home.hasPairing()) builder.setNeutralButton("删除配对", (dialog, which) ->
            new AlertDialog.Builder(this).setTitle("删除本机配对？")
                .setMessage("下次连接需要重新输入配对码。请同时在电脑端移除这部手机的授权。")
                .setNegativeButton("取消", null).setPositiveButton("删除", (d,w) -> {
                    home.forget();
                    refresh();
                }).show());
        AlertDialog dialog = builder.show();
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
            String ip = field.getText().toString().trim();
            if (away ? !HomeStream.isRemoteAddress(ip) : !HomeStream.isHomeAddress(ip)) {
                field.setError(away ? "请输入电脑的 Tailscale IPv4 地址" : "只支持家庭网段 192.168.1.1 至 192.168.1.254");
                return;
            }
            options.edit().putString(away ? "remoteAddress" : "address", ip)
                    .putBoolean("useRemote", away).apply();
            dialog.dismiss();
            refresh();
        });
    }

    private void showAbout() {
        cancel();
        StringBuilder text = new StringBuilder("GTA6 家庭串流 " + updates.version
                + "\n基于 Moonlight Android 12.2 修改 · GPLv3\n\n");
        for (String file : new String[]{"NOTICE.txt", "LICENSE"}) {
            try (InputStream input = getAssets().open(file)) {
                ByteArrayOutputStream bytes = new ByteArrayOutputStream();
                byte[] block = new byte[4096];
                for (int n; (n = input.read(block)) > 0;) bytes.write(block, 0, n);
                text.append(new String(bytes.toByteArray(), StandardCharsets.UTF_8)).append("\n\n");
            } catch (java.io.IOException ignored) {
                text.append("https://github.com/moonlight-stream/moonlight-android\n");
            }
        }
        new AlertDialog.Builder(this).setTitle("关于与开源许可").setMessage(text)
                .setPositiveButton("关闭", null).show();
    }

    private int dp(int value) { return Math.round(value * getResources().getDisplayMetrics().density); }

    private LinearLayout stack() {
        LinearLayout view = new LinearLayout(this);
        view.setOrientation(LinearLayout.VERTICAL);
        return view;
    }

    private TextView label(String text, int size, int color) {
        TextView view = new TextView(this);
        view.setText(text);
        view.setTextColor(color);
        view.setTextSize(size);
        view.setLineSpacing(dp(2), 1);
        return view;
    }

    private GradientDrawable shape(int color, int radius) {
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(color);
        bg.setCornerRadius(dp(radius));
        return bg;
    }

    private Button button(String label, boolean primary) {
        Button view = new Button(this);
        view.setAllCaps(false);
        view.setText(label);
        view.setTypeface(Typeface.DEFAULT_BOLD);
        view.setTextSize(primary ? 18 : 15);
        view.setTextColor(primary ? 0xff0d2431 : WHITE);
        view.setMinHeight(dp(primary ? 56 : 48));
        view.setBackground(new RippleDrawable(ColorStateList.valueOf(0x448399ff),
                shape(primary ? MINT : 0xff2c395c, 15), null));
        return view;
    }

    private void add(LinearLayout parent, View child, int space) {
        LinearLayout.LayoutParams size = new LinearLayout.LayoutParams(FILL, WRAP);
        size.topMargin = dp(space);
        parent.addView(child, size);
    }
}
