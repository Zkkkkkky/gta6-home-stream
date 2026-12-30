package cn.home.streamgateway;

import android.Manifest;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothProfile;
import android.content.Context;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Looper;
import android.view.InputDevice;

import org.lsposed.hiddenapibypass.HiddenApiBypass;

import java.io.IOException;
import java.lang.reflect.Method;
import java.lang.reflect.Modifier;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * One short, user-initiated test on an already connected DualSense. All calls except
 * the Android service callbacks run on the test worker. The caller owns the effects
 * and sends its release report before closing this transport.
 *
 * Bluetooth compatibility based on Starwire v0.3.0 and Moonlight V+ (GPL-3.0).
 * https://github.com/SicarioGaming/Starwire/tree/v0.3.0/app/src/main/java/com/limelight/binding/input/dualsense
 * https://github.com/qiin2333/moonlight-vplus
 */
final class DualSenseBluetooth implements TriggerPulse.Pad {
    private static final int HID_HOST = 4;
    private static final int SONY = 0x054c, DS5 = 0x0ce6, EDGE = 0x0df2;
    private static final String PERMISSION = "请允许「附近的设备」权限后重试。";
    private static final String UNSUPPORTED = "此系统未提供可用的蓝牙手柄输出接口。";
    private static final String MULTIPLE = "检测到多个 DualSense，请只连接要测试的那一只。";
    private static final String MAC = "(?:[0-9a-f]{2}:){5}[0-9a-f]{2}";
    private static final Pattern BT_ADDRESS = Pattern.compile(
            "(?i)bluetooth(?:address)?\\s*[:=]\\s*(" + MAC + ")");
    private static final Pattern BARE_ADDRESS = Pattern.compile("(?i)" + MAC);

    private final Context context;
    private final int requestedId;
    private final CountDownLatch ready = new CountDownLatch(1);
    private final List<Method> outputs = new ArrayList<>();
    private BluetoothAdapter adapter;
    private BluetoothDevice target;
    private String model = "DualSense";
    // Guarded by this. A late connection must also release the proxy after a timeout.
    private BluetoothProfile proxy;
    private boolean started, closed, lost;

    DualSenseBluetooth(Context context) {
        this(context, -1);
    }

    DualSenseBluetooth(Context context, int requestedId) {
        this.context = context.getApplicationContext();
        this.requestedId = requestedId;
    }

    @Override public String name() {
        return model; // Never display the Bluetooth name, address, or device descriptor.
    }

    private final BluetoothProfile.ServiceListener listener = new BluetoothProfile.ServiceListener() {
        @Override public void onServiceConnected(int profile, BluetoothProfile connected) {
            if (profile != HID_HOST) return;
            synchronized (DualSenseBluetooth.this) {
                if (connected == proxy) return;
                if (!closed && !lost && proxy == null) {
                    proxy = connected;
                    ready.countDown();
                    return;
                }
            }
            releaseProxy(connected);
        }

        @Override public void onServiceDisconnected(int profile) {
            if (profile != HID_HOST) return;
            synchronized (DualSenseBluetooth.this) {
                lost = true;
                ready.countDown();
            }
        }
    };

    private void checkPermission() throws IOException {
        if (Build.VERSION.SDK_INT < 31) throw new IOException("蓝牙扳机测试需要 Android 12 或以上版本。");
        if (context.checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT)
                != PackageManager.PERMISSION_GRANTED) throw new IOException(PERMISSION);
    }

    private synchronized BluetoothProfile activeProxy() throws IOException {
        if (closed || lost || proxy == null) throw new IOException("蓝牙手柄服务已断开，请重新测试。");
        return proxy;
    }

    @Override public void open() throws IOException {
        synchronized (this) {
            if (started || closed) throw new IOException("请重新开始扳机测试。");
            started = true;
        }
        boolean opened = false;
        try {
            if (Looper.myLooper() == Looper.getMainLooper()) throw new IOException("扳机测试需要在后台执行。");
            checkPermission();
            BluetoothManager manager = (BluetoothManager) context.getSystemService(Context.BLUETOOTH_SERVICE);
            adapter = manager == null ? null : manager.getAdapter();
            if (adapter == null || !adapter.isEnabled()) throw new IOException("请先打开手机蓝牙并连接 DualSense。");
            if (!adapter.getProfileProxy(context, listener, HID_HOST)) throw new IOException(UNSUPPORTED);
            if (!ready.await(4, TimeUnit.SECONDS)) throw new IOException("等待蓝牙手柄服务超时，请重连手柄后重试。");
            checkPermission();
            BluetoothProfile host = activeProxy();
            selectPad(host);
            resolveOutputs(host.getClass());
            opened = true;
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IOException("扳机测试已取消。");
        } catch (SecurityException e) {
            throw new IOException("无法访问蓝牙手柄，请检查「附近的设备」权限和系统限制。");
        } catch (RuntimeException | LinkageError e) {
            throw new IOException(UNSUPPORTED);
        } finally {
            if (!opened) close();
        }
    }

    private void selectPad(BluetoothProfile host) throws IOException {
        InputDevice pad = null;
        int selectedId = -1;
        for (int id : InputDevice.getDeviceIds()) {
            InputDevice input = InputDevice.getDevice(id);
            if (input == null || input.isVirtual() || input.getVendorId() != SONY
                    || (input.getProductId() != DS5 && input.getProductId() != EDGE)
                    || !(input.supportsSource(InputDevice.SOURCE_GAMEPAD)
                    || input.supportsSource(InputDevice.SOURCE_JOYSTICK))) continue;
            if (pad != null) throw new IOException(MULTIPLE);
            pad = input;
            selectedId = id;
        }
        if (pad == null) throw new IOException("未识别到 DualSense，请先在手机蓝牙设置中连接手柄。");
        if (requestedId >= 0 && selectedId != requestedId)
            throw new IOException("手柄已更换，请重新连接。");
        boolean edge = pad.getProductId() == EDGE;
        model = edge ? "DualSense Edge" : "DualSense";

        // Some ROMs omit the Bluetooth address from the InputDevice. Never fall
        // back to a name when we do have an address, or to a generic DS4 name.
        String address = addressOf(pad);
        int candidates = 0;
        for (BluetoothDevice device : host.getConnectedDevices()) {
            boolean exact = address != null && address.equalsIgnoreCase(device.getAddress());
            String name = device.getName();
            String lower = name == null ? "" : name.toLowerCase(Locale.ROOT);
            if (!exact && !lower.contains("dualsense")) continue;
            if (++candidates > 1) throw new IOException(MULTIPLE);
            if (exact || (address == null && edge == lower.contains("edge"))) target = device;
        }
        if (target == null) throw new IOException("无法确认蓝牙手柄身份，请断开 USB 并通过手机蓝牙重连 DualSense。");
    }

    private static String addressOf(InputDevice pad) {
        String descriptor = pad.getDescriptor();
        if (descriptor != null && BARE_ADDRESS.matcher(descriptor).matches()) return descriptor;
        Matcher matcher = BT_ADDRESS.matcher(descriptor + "\n" + pad);
        return matcher.find() ? matcher.group(1) : null;
    }

    // Inspect just the HID proxy. No process-wide hidden API exemptions.
    private void resolveOutputs(Class<?> type) throws IOException {
        List<Method> fallback = new ArrayList<>();
        for (Class<?> c = type; c != null && c != Object.class; c = c.getSuperclass()) {
            for (Object member : HiddenApiBypass.getDeclaredMethods(c)) {
                if (!(member instanceof Method)) continue;
                Method m = (Method) member;
                boolean set = "setReport".equals(m.getName());
                if (!set && !"sendData".equals(m.getName())) continue;
                Class<?>[] p = m.getParameterTypes();
                if (Modifier.isStatic(m.getModifiers()) || p.length != (set ? 3 : 2)
                        || p[0] != BluetoothDevice.class
                        || (m.getReturnType() != boolean.class && m.getReturnType() != Boolean.class)) continue;
                if (set && p[1] != byte.class && p[1] != Byte.class
                        && p[1] != int.class && p[1] != Integer.class) continue;
                Class<?> payload = p[p.length - 1];
                if (payload != byte[].class && payload != String.class) continue;
                List<Method> methods = set ? fallback : outputs;
                if (payload == byte[].class) methods.add(0, m);
                else methods.add(m);
            }
        }
        // setReport can claim success without applying anything. Only use it
        // when the ROM has no sendData form, never to mask a failed sendData.
        if (outputs.isEmpty()) outputs.addAll(fallback);
        if (outputs.isEmpty()) throw new IOException(UNSUPPORTED);
    }

    private static String hex(byte[] bytes) {
        String digits = "0123456789ABCDEF";
        StringBuilder out = new StringBuilder(bytes.length * 2);
        for (byte b : bytes) out.append(digits.charAt((b & 255) >>> 4)).append(digits.charAt(b & 15));
        return out.toString();
    }

    @Override public void send(byte[] report) throws IOException {
        if (report == null || report.length != 78 || report[0] != 0x31) throw new IOException("扳机数据格式错误。");
        try {
            checkPermission();
            BluetoothProfile host = activeProxy();
            if (target == null || !host.getConnectedDevices().contains(target)) {
                throw new IOException("DualSense 已断开，请重连后再次测试。");
            }
            for (int i = 0; i < outputs.size(); i++) {
                Method method = outputs.get(i);
                Class<?>[] p = method.getParameterTypes();
                Object data = p[p.length - 1] == String.class ? hex(report) : report.clone();
                Object type = Byte.valueOf((byte) 2); // HID output report
                if (p[1] == int.class || p[1] == Integer.class) type = Integer.valueOf(2);
                Object[] args = p.length == 2 ? new Object[]{target, data} : new Object[]{target, type, data};
                try {
                    method.setAccessible(true);
                    if (Boolean.TRUE.equals(method.invoke(host, args))) {
                        if (i != 0) outputs.add(0, outputs.remove(i));
                        return;
                    }
                } catch (ReflectiveOperationException | RuntimeException ignored) {
                    // An OEM overload may be unsupported. Do not expose Bluetooth identifiers.
                }
            }
            throw new IOException("手机未接受扳机指令，请检查手柄连接和系统蓝牙兼容性。");
        } catch (SecurityException e) {
            throw new IOException(PERMISSION);
        } catch (RuntimeException | LinkageError e) {
            throw new IOException("蓝牙手柄通信失败，请重连后重试。");
        }
    }

    private void releaseProxy(BluetoothProfile host) {
        try {
            adapter.closeProfileProxy(HID_HOST, host);
        } catch (RuntimeException ignored) {
            // The Bluetooth process may already have stopped.
        }
    }

    @Override public void close() {
        BluetoothProfile old;
        synchronized (this) {
            if (closed) return;
            closed = true;
            old = proxy;
            proxy = null;
            ready.countDown();
        }
        target = null;
        outputs.clear();
        if (old != null) releaseProxy(old);
    }
}
