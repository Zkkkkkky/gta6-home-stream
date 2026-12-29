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
import com.limelight.HomeStream;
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
    private boolean foreground, busy, autoPending, retrying;
    private String status, pin;
    private long reconnectAfter;
    private AlertDialog cancelPrompt;
    private Button connect, edit, settings, updateButton;
    private TextView message, code, caption, profile;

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
        autoPending = state == null && automatic();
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

    private String address() { return options.getString("address", DEFAULT_ADDRESS); }
    private boolean automatic() { return options.getBoolean("auto", true); }

    @Override public void onConfigurationChanged(Configuration config) {
        super.onConfigurationChanged(config);
        layout();
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        if (Intent.ACTION_MAIN.equals(intent.getAction()) && !busy && !updates.active()) {
            checkPending = true;
            autoPending = automatic();
            retrying = false;
            if (foreground) schedule();
        }
    }

    @Override protected void onResume() {
        super.onResume();
        foreground = true;
        updates.resume();
        updateControls();
        refresh();
        schedule();
    }

    private void schedule() {
        if (!foreground || updates.active()) return;
        if (checkPending && !busy) {
            checkPending = false;
            updates.check(address(), true);
            return;
        }
        if (!autoPending || busy) return;
        autoPending = false;
        busy = true;
        status = retrying ? "连接暂时中断，即将重试…" : "正在连接家中电脑…";
        refresh();
        handler.postDelayed(start, retrying ? 12000 : 400);
    }

    void updateFinished(boolean continueLaunch) {
        if (!continueLaunch) autoPending = false;
        if (foreground && !isFinishing()) schedule();
    }

    private void begin() {
        if (!foreground) {
            busy = false;
            autoPending = true;
            return;
        }
        busy = true;
        pin = null;
        long remaining = reconnectAfter - SystemClock.elapsedRealtime();
        if (remaining > 0) {
            status = "正在等电脑释放旧请求，几秒后自动连接…";
            refresh();
            handler.removeCallbacks(start);
            handler.postDelayed(start, remaining);
            return;
        }
        status = "正在连接家中电脑…";
        refresh();
        home.connect(address());
    }

    private void cancel() {
        updates.interruptCheck();
        if (pin != null) reconnectAfter = SystemClock.elapsedRealtime() + 7000;
        handler.removeCallbacks(start);
        home.cancel();
        autoPending = busy = retrying = false;
        pin = status = null;
        refresh();
    }

    private void pressConnect() {
        if (!busy) {
            updates.interruptCheck();
            autoPending = false;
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
        pin = value;
        status = "请在 4 分钟内打开电脑上的「GTA6 家庭串流」，输入上方四位码并点「确认配对」。";
        refresh();
    }

    @Override public void onError(String text) {
        if (pin != null) reconnectAfter = SystemClock.elapsedRealtime() + 7000;
        busy = retrying = false;
        onStatus(text);
    }

    @Override public void onReady(Intent stream) {
        busy = false;
        updateControls();
        onStatus("正在打开 GTA6…");
        if (isFinishing()) return;
        if (!foreground) {
            autoPending = true;
            return;
        }
        stream.putExtra("homeRetry", !retrying);
        startActivityForResult(stream, PLAY);
    }

    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (updates.result(request, result)) return;
        if (request == PLAY) {
            retrying = result == RESULT_FIRST_USER && !retrying;
            autoPending = retrying || (result == RESULT_OK && automatic());
            status = null;
        }
    }

    private void refresh() {
        boolean paired = home.hasPairing();
        String text = status != null ? status : paired
                ? "点下方按钮，启动游戏或继续上次的进度。"
                : "手机连接家中 Wi-Fi 后，点下方按钮获取配对码。";
        message.setText(text);
        caption.setText(pin != null ? "电脑配对码" : busy ? "正在连接" : paired ? "已配对" : "首次连接");
        code.setVisibility(pin == null ? View.GONE : View.VISIBLE);
        code.setText(pin == null ? "" : pin);
        if (pin != null) getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        else getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        edit.setText(address() + "    ›");
        updateButton.setEnabled(!busy);
        updateButton.setAlpha(busy ? 0.55f : 1f);
        connect.setText(pin != null ? "取消配对" : busy ? "取消连接" : paired ? "开始或继续游戏" : "连接电脑");
        SharedPreferences p = PreferenceManager.getDefaultSharedPreferences(this);
        String res = p.getString("list_resolution", "1280x720");
        profile.setText(res.substring(res.lastIndexOf('x') + 1) + "p   /   " +
                p.getString("list_fps", "60") + " 帧   /   " +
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
        title.addView(label("家庭串流", 14, MINT));
        TextView game = label("GTA6", 34, WHITE);
        game.setTypeface(Typeface.DEFAULT_BOLD);
        title.addView(game);
        heading.addView(title);
        top.addView(heading);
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
        edit.setOnClickListener(v -> showAddress());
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
        Switch auto = new Switch(this);
        auto.setText("打开时自动连接");
        auto.setTextColor(WHITE);
        auto.setTextSize(15);
        auto.setMinHeight(dp(48));
        auto.setChecked(automatic());
        auto.setOnCheckedChangeListener((v, checked) -> {
            options.edit().putBoolean("auto", checked).apply();
            if (!checked && (busy || autoPending)) cancel();
        });
        add(controls, auto, 0);
        settings = button("画质与手柄设置", false);
        settings.setOnClickListener(v -> {
            cancel();
            HomeRenderer.prepare(this, () -> {
                if (foreground && !isFinishing() && !isDestroyed())
                    startActivity(new Intent(this, StreamSettings.class));
            });
        });
        add(controls, settings, 7);
        LinearLayout links = new LinearLayout(this);
        updateButton = button("检查更新  ·  " + updates.version, false);
        updateButton.setBackgroundColor(0);
        updateButton.setTextColor(MINT);
        updateButton.setTextSize(13);
        updateButton.setPadding(0, 0, 0, 0);
        updateButton.setOnClickListener(v -> {
            if (busy) return;
            autoPending = false;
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

    private void showAddress() {
        cancel();
        EditText field = new EditText(this);
        field.setSingleLine();
        field.setInputType(InputType.TYPE_CLASS_PHONE);
        field.setText(address());
        field.setSelectAllOnFocus(true);
        AlertDialog.Builder builder = new AlertDialog.Builder(this)
                .setTitle("电脑地址").setMessage("请填写电脑端「GTA6 家庭串流」显示的局域网地址。")
                .setView(field).setPositiveButton("连接", null).setNegativeButton("取消", null);
        if (home.hasPairing()) builder.setNeutralButton("删除配对", (dialog, which) ->
            new AlertDialog.Builder(this).setTitle("删除本机配对？")
                .setMessage("下次连接需要重新输入配对码。请同时在电脑端移除这部手机的授权。")
                .setNegativeButton("取消", null).setPositiveButton("删除", (d,w) -> {
                    home.forget();
                    refresh();
                }).show());
        AlertDialog dialog = builder.show();
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
            String ip = field.getText().toString().trim();
            if (!HomeStream.isHomeAddress(ip)) {
                field.setError("只支持家庭网段 192.168.1.1 至 192.168.1.254");
                return;
            }
            options.edit().putString("address", ip).apply();
            dialog.dismiss();
            begin();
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
