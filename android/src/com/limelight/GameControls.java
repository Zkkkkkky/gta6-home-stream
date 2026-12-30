package com.limelight;

import android.annotation.SuppressLint;
import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Insets;
import android.graphics.Paint;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.content.res.ColorStateList;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewConfiguration;
import android.view.WindowInsets;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

/** One in-window overlay per connected Game. Never pause or replace the stream's surface. */
final class GameControls extends FrameLayout {
    interface Host {
        void metrics(int mode);
        boolean supports(int height);
        void change(int height);
        void quit();
        void expanded(boolean open);
        default String triggerStatus() { return null; }
        default boolean triggersOn() { return false; }
        default boolean canToggleTriggers() { return false; }
        default void toggleTriggers() {}
    }

    private static final int WHITE = 0xfff5f7ff, TEXT = 0xffbfcae1, MINT = 0xff68ecd4;
    private static final int CARD = 0xfa151e34, KEY = 0xff2a3856, INK = 0xff0c2630;
    private static final int RED = 0xffffacaa, DARK_RED = 0xff452937;
    private static final int[] SIZES = {0, 540, 720, 1080, 1440, 2160};
    private final Host host;
    private final boolean remote, saver;
    private final int original;
    private final String dimensions;
    private final Handle handle;
    private final FrameLayout shade;
    private final ScrollView sheet;
    private final LinearLayout body;
    private final TextView[] sizes = new TextView[SIZES.length], modes = new TextView[3];
    private TextView apply, hint;
    private int mode, selected;
    private boolean confirming, multi;

    GameControls(FrameLayout parent, Host host, boolean remote, boolean saver,
                 int mode, int original, int width, int height) {
        super(parent.getContext());
        this.host = host;
        this.mode = mode;
        this.original = original;
        this.remote = remote;
        this.saver = saver;
        dimensions = width + " × " + height;
        shade = new FrameLayout(getContext());
        shade.setVisibility(GONE);
        shade.setBackgroundColor(0x78020815);
        shade.setOnClickListener(v -> close());
        addView(shade, new LayoutParams(-1, -1));
        sheet = new ScrollView(getContext());
        sheet.setVerticalScrollBarEnabled(true);
        sheet.setBackground(box(CARD, 20));
        sheet.setElevation(dp(10));
        body = new LinearLayout(getContext());
        body.setOrientation(LinearLayout.VERTICAL);
        body.setClickable(true); // Card whitespace must not dismiss or tap the game.
        body.setPadding(dp(18), dp(8), dp(18), dp(16));
        sheet.addView(body, new ScrollView.LayoutParams(-1, -2));
        shade.addView(sheet, new LayoutParams(dp(390), -2, Gravity.CENTER));
        handle = new Handle(getContext());
        addView(handle, new LayoutParams(dp(46), dp(44)));
        setOnApplyWindowInsetsListener((view, insets) -> {
            Insets i = insets.getInsets(WindowInsets.Type.displayCutout() | WindowInsets.Type.systemBars());
            setPadding(i.left, i.top, i.right, i.bottom);
            return insets;
        });
        parent.addView(this, new LayoutParams(-1, -1));
        requestApplyInsets();
    }

    private int dp(int value) { return Math.round(value * getResources().getDisplayMetrics().density); }

    private GradientDrawable box(int color, int radius) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(color);
        d.setCornerRadius(dp(radius));
        return d;
    }

    private void tint(TextView v, int bg, int fg) {
        v.setTextColor(fg);
        v.setBackground(new RippleDrawable(ColorStateList.valueOf(0x33ffffff), box(bg, 11), null));
    }

    private TextView text(String label, int sp, int color, boolean bold) {
        TextView v = new TextView(getContext());
        v.setText(label);
        v.setTextSize(sp);
        v.setTextColor(color);
        v.setGravity(Gravity.CENTER_VERTICAL);
        v.setIncludeFontPadding(false);
        if (bold) v.setTypeface(Typeface.DEFAULT_BOLD);
        return v;
    }

    private LinearLayout row(int gap) {
        LinearLayout r = new LinearLayout(getContext());
        r.setGravity(Gravity.CENTER_VERTICAL);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.topMargin = dp(gap);
        body.addView(r, lp);
        return r;
    }

    private TextView key(LinearLayout row, String title, int height, OnClickListener action) {
        TextView v = text(title, 14, WHITE, true);
        v.setGravity(Gravity.CENTER);
        v.setPadding(0, dp(5), 0, dp(5));
        v.setMinHeight(dp(height));
        v.setOnClickListener(action);
        v.setFocusable(false);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, -2, 1);
        if (row.getChildCount() != 0) lp.leftMargin = dp(7);
        row.addView(v, lp);
        tint(v, KEY, WHITE);
        return v;
    }

    private void heading(String title) {
        body.removeAllViews();
        sheet.scrollTo(0, 0);
        LinearLayout r = row(0);
        TextView t = text(title, 19, WHITE, true);
        t.setAccessibilityHeading(true);
        r.addView(t, new LinearLayout.LayoutParams(0, -2, 1));
        TextView x = text("×", 25, TEXT, false);
        x.setGravity(Gravity.CENTER);
        x.setContentDescription("关闭控制面板");
        x.setOnClickListener(v -> close());
        r.addView(x, dp(42), dp(42));
    }

    private void mainPage() {
        confirming = false;
        heading("串流控制");
        LinearLayout stats = row(3);
        stats.addView(text("性能面板", 14, WHITE, true), new LinearLayout.LayoutParams(dp(87), -2));
        String[] names = {"隐藏", "简洁", remote ? "详细" : "显示"};
        for (int m = 0; m < names.length; m++) {
            if (m == 1 && !remote) continue;
            final int value = m;
            modes[m] = key(stats, names[m], 38, v -> {
                mode = value;
                host.metrics(mode);
                highlight();
            });
        }
        String triggers = host.triggerStatus();
        if (triggers != null) {
            LinearLayout pad = row(11);
            LinearLayout label = new LinearLayout(getContext());
            label.setOrientation(LinearLayout.VERTICAL);
            label.addView(text("PS5 自适应扳机", 14, WHITE, true));
            TextView status = text(triggers, 12, TEXT, false);
            label.addView(status);
            pad.addView(label, new LinearLayout.LayoutParams(0, -2, 2.5f));
            if (host.canToggleTriggers()) {
                TextView toggle = key(pad, host.triggersOn() ? "关闭" : "开启", 40, v -> {
                    host.toggleTriggers();
                    ((TextView) v).setText(host.triggersOn() ? "关闭" : "开启");
                    status.setText(host.triggerStatus());
                });
                toggle.setContentDescription("切换游戏自适应扳机");
            }
            status.postDelayed(new Runnable() {
                @Override public void run() {
                    if (!status.isAttachedToWindow() || !isOpen() || confirming) return;
                    String current = host.triggerStatus();
                    status.setText(current == null ? "手柄已断开" : current);
                    status.postDelayed(this, 600);
                }
            }, 600);
        }
        LinearLayout title = row(14);
        title.addView(text("串流分辨率", 14, WHITE, true), new LinearLayout.LayoutParams(0, -2, 1));
        title.addView(text("当前  " + dimensions, 13, TEXT, false));
        LinearLayout line = null;
        for (int i = 0; i < SIZES.length; i++) {
            final int h = SIZES[i];
            if (i % 3 == 0) line = row(7);
            sizes[i] = key(line, h == 0 ? "自动" : h + "p", 38, v -> {
                selected = h;
                highlight();
            });
            sizes[i].setEnabled(host.supports(h));
        }
        hint = text("", 12, TEXT, false);
        row(9).addView(hint);
        LinearLayout actions = row(13);
        tint(key(actions, "退出游戏", 43, v -> confirmExit()), DARK_RED, RED);
        apply = key(actions, "", 43, v -> {
            close();
            if (selected != original) host.change(selected);
        });
        tint(apply, MINT, INK);
        highlight();
    }

    private void highlight() {
        for (int i = 0; i < modes.length; i++) if (modes[i] != null) mark(modes[i], i == mode);
        for (int i = 0; i < sizes.length; i++) mark(sizes[i], selected == SIZES[i]);
        apply.setText(selected == original ? "继续游戏" : "应用分辨率");
        hint.setText(selected != original ? "切换时会短暂重连，电脑上的游戏继续运行。"
                : saver ? "异地省流已开启，最高 720p。" : "自动沿用首页画质设置。更改仅对本次游戏生效。");
    }

    private void mark(TextView v, boolean checked) {
        v.setSelected(checked);
        v.setAlpha(v.isEnabled() ? 1f : .4f);
        tint(v, checked ? 0xff204b50 : KEY, checked ? MINT : TEXT);
    }

    private void confirmExit() {
        confirming = true;
        heading("同时退出电脑上的 GTA6？");
        TextView message = text("请先保存进度。\n若游戏弹出退出提示，请在画面中继续确认。", 15, TEXT, false);
        message.setLineSpacing(dp(3), 1);
        row(10).addView(message);
        LinearLayout actions = row(22);
        key(actions, "取消", 46, v -> mainPage());
        tint(key(actions, "确认退出", 46, v -> {
            if (confirming && isOpen()) {
                close();
                host.quit();
            }
        }), RED, 0xff42191f);
    }

    // Observe the unsplit stream before the ViewGroup assigns each finger a target.
    // Don't open the menu while a stick or another game control is held down.
    void observe(MotionEvent e) {
        if (e.getActionMasked() == MotionEvent.ACTION_DOWN) multi = false;
        if (e.getPointerCount() > 1) multi = true;
    }

    boolean isOpen() { return shade.getVisibility() == VISIBLE; }
    boolean back() {
        if (!isOpen()) return false;
        if (confirming) mainPage(); else close();
        return true;
    }

    void close() {
        if (!isOpen()) return;
        confirming = false;
        shade.setVisibility(GONE);
        handle.setVisibility(VISIBLE);
        host.expanded(false);
    }

    void hideForPip(boolean hide) {
        close();
        setVisibility(hide ? GONE : VISIBLE);
        if (!hide) bringToFront();
    }

    @Override protected void onMeasure(int widthSpec, int heightSpec) {
        int room = MeasureSpec.getSize(widthSpec) - getPaddingLeft() - getPaddingRight();
        sheet.getLayoutParams().width = Math.min(dp(390), Math.max(1, room - dp(16)));
        super.onMeasure(widthSpec, heightSpec);
    }

    @Override protected void onLayout(boolean changed, int l, int t, int r, int b) {
        super.onLayout(changed, l, t, r, b);
        int available = getWidth() - getPaddingRight() - getPaddingLeft() - handle.getWidth();
        handle.setTranslationX(Math.max(0, available) * handle.fx);
        int vertical = getHeight() - getPaddingBottom() - getPaddingTop() - handle.getHeight();
        handle.setTranslationY(Math.max(0, vertical) * handle.fy);
    }

    /** Small sliders glyph on a larger hit area. Drag it clear of custom gamepads. */
    private final class Handle extends View {
        final Paint pen = new Paint(Paint.ANTI_ALIAS_FLAG);
        float fx = .79f, fy = .01f, downX, downY, startX, startY;
        final int slop;
        boolean dragging;

        Handle(Context context) {
            super(context);
            slop = ViewConfiguration.get(context).getScaledTouchSlop();
            setContentDescription("打开串流控制面板");
            setOnClickListener(v -> {
                if (multi || !isShown() || isOpen()) return;
                selected = original;
                mainPage();
                shade.setVisibility(VISIBLE);
                setVisibility(GONE);
                host.expanded(true);
            });
        }

        @Override protected void onDraw(Canvas c) {
            c.scale(getResources().getDisplayMetrics().density, getResources().getDisplayMetrics().density);
            pen.setColor(0xb0101a30);
            c.drawRoundRect(5, 8, 41, 36, 14, 14, pen);
            pen.setStrokeCap(Paint.Cap.ROUND);
            pen.setStrokeWidth(1.6f);
            pen.setColor(0xffc1fff3);
            c.drawLine(15, 19, 31, 19, pen);
            c.drawLine(15, 25, 31, 25, pen);
            c.drawCircle(20, 19, 2.4f, pen);
            c.drawCircle(26, 25, 2.4f, pen);
        }

        @SuppressLint("ClickableViewAccessibility")
        @Override public boolean onTouchEvent(MotionEvent e) {
            switch (e.getActionMasked()) {
                case MotionEvent.ACTION_DOWN:
                    downX = e.getRawX(); downY = e.getRawY();
                    startX = getTranslationX(); startY = getTranslationY();
                    dragging = false;
                    break;
                case MotionEvent.ACTION_MOVE:
                    float dx = e.getRawX() - downX, dy = e.getRawY() - downY;
                    if (multi || !dragging && Math.hypot(dx, dy) < slop) break;
                    dragging = true;
                    int w = GameControls.this.getWidth() - GameControls.this.getPaddingLeft()
                            - GameControls.this.getPaddingRight() - getWidth();
                    int h = GameControls.this.getHeight() - GameControls.this.getPaddingTop()
                            - GameControls.this.getPaddingBottom() - getHeight();
                    fx = Math.min(1, Math.max(0, (startX + dx) / Math.max(w, 1)));
                    fy = Math.min(1, Math.max(0, (startY + dy) / Math.max(h, 1)));
                    setTranslationX(fx * w);
                    setTranslationY(fy * h);
                    break;
                case MotionEvent.ACTION_UP:
                    if (!dragging && !multi) performClick();
                    break;
            }
            return true;
        }
    }
}
