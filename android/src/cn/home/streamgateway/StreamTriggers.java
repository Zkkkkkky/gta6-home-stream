package cn.home.streamgateway;

import android.Manifest;
import android.content.Context;
import android.content.pm.PackageManager;
import android.os.Build;

import com.limelight.PadBattery;

import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.function.Consumer;

/** Bound to one Game. Only a physical DualSense assigned a Moonlight slot can receive effects. */
public final class StreamTriggers {
    private static final ScheduledExecutorService OUTPUT = Executors.newSingleThreadScheduledExecutor();
    private static final String PREF = "game_triggers";
    private volatile TriggerStream route;
    private Context app;
    private boolean enabled, foreground, ended;
    private int id = -1, slot = -1;
    private Consumer<PadBattery> batteryListener;
    private PadBattery battery;

    public synchronized void configure(Context context) {
        app = context.getApplicationContext();
        enabled = app.getSharedPreferences("gateway_v2", Context.MODE_PRIVATE).getBoolean(PREF, true);
    }

    public synchronized void bind(int number, int deviceId) {
        if (ended || deviceId < 0 || number < 0 || number >= 16) return;
        boolean changed = id != deviceId || slot != number;
        if (changed) detach();
        slot = number;
        id = deviceId;
        if (changed) setBattery(PadBattery.UNKNOWN);
        update();
    }

    public synchronized void removed(int deviceId) {
        if (deviceId == id) {
            id = slot = -1;
            setBattery(null);
            detach();
        }
    }

    // Battery data comes from InputDevice, independently of HID output permission.
    public synchronized void onBattery(Consumer<PadBattery> listener) {
        if (ended) return;
        batteryListener = listener;
        if (listener != null) listener.accept(battery);
    }

    public synchronized void reportBattery(int deviceId, int number, PadBattery reading) {
        if (ended || id < 0 || id != deviceId || slot != number || reading == null) return;
        if (battery != null && battery.percent == reading.percent && battery.charging == reading.charging) return;
        setBattery(reading);
    }

    private void setBattery(PadBattery reading) {
        battery = reading;
        if (batteryListener != null) batteryListener.accept(reading);
    }

    public synchronized void visible(boolean active) {
        foreground = active;
        update();
    }

    public synchronized void end() {
        ended = true;
        batteryListener = null;
        battery = null;
        detach();
    }

    private boolean permitted() {
        return app != null && Build.VERSION.SDK_INT >= 31 &&
                app.checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT) == PackageManager.PERMISSION_GRANTED;
    }

    private void update() {
        if (!ended && foreground && enabled && id >= 0 && permitted()) {
            if (route == null) route = new TriggerStream(slot, new DualSenseBluetooth(app, id), OUTPUT);
        } else detach();
    }

    private void detach() {
        TriggerStream old = route;
        route = null;
        if (old != null) old.stop();
    }

    public void accept(int number, int flags, int lt, int rt, byte[] left, byte[] right) {
        TriggerStream active = route;
        if (active != null) active.accept(number, flags, lt, rt, left, right);
    }

    public synchronized boolean enabled() { return enabled; }

    public synchronized void toggle() {
        if (ended || !permitted()) return;
        enabled = !enabled;
        app.getSharedPreferences("gateway_v2", Context.MODE_PRIVATE).edit().putBoolean(PREF, enabled).apply();
        update();
    }

    public synchronized String status() {
        if (id < 0 || Build.VERSION.SDK_INT < 31) return null;
        if (!permitted()) return "请先到首页授权蓝牙扳机测试";
        if (!enabled) return "已关闭游戏扳机";
        return route == null ? "已暂停" : route.status();
    }

    public synchronized boolean canToggle() { return permitted(); }
}
