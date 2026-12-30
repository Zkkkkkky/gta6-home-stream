"""Exercise the real Bluetooth transport against fake Android HID profiles, without a phone."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


SOURCE = Path(__file__).resolve().parents[1] / "android/src/cn/home/streamgateway/DualSenseBluetooth.java"

# Only the platform methods that the transport may call. No scan, connect, bond or global exemptions.
STUBS = {
    "android.Manifest": """public class Manifest { public static class permission {
        public static final String BLUETOOTH_CONNECT = "connect";
    }}""",
    "android.os.Build": "public class Build { public static class VERSION { public static int SDK_INT = 31; }}",
    "android.os.Looper": """public class Looper {
        public static Looper myLooper() { return null; }
        public static Looper getMainLooper() { return new Looper(); }
    }""",
    "android.content.pm.PackageManager": "public class PackageManager { public static final int PERMISSION_GRANTED = 0; }",
    "android.content.Context": """public class Context {
        public static final String BLUETOOTH_SERVICE = "bluetooth";
        public int permission;
        public Context getApplicationContext() { return this; }
        public int checkSelfPermission(String name) { return permission; }
        public Object getSystemService(String name) { return new android.bluetooth.BluetoothManager(); }
    }""",
    "android.view.InputDevice": """public class InputDevice {
        public static final int SOURCE_GAMEPAD = 1, SOURCE_JOYSTICK = 2;
        public static int vendor = 0x054c, product = 0x0ce6;
        public static String description = "";
        public static int[] getDeviceIds() { return new int[]{1}; }
        public static InputDevice getDevice(int id) { return new InputDevice(); }
        public boolean supportsSource(int type) { return type == SOURCE_JOYSTICK; }
        public boolean isVirtual() { return false; }
        public int getVendorId() { return vendor; }
        public int getProductId() { return product; }
        public String getDescriptor() { return description; }
    }""",
    "android.bluetooth.BluetoothProfile": """public interface BluetoothProfile {
        java.util.List<BluetoothDevice> getConnectedDevices();
        interface ServiceListener {
            void onServiceConnected(int profile, BluetoothProfile host);
            void onServiceDisconnected(int profile);
        }
    }""",
    "android.bluetooth.BluetoothDevice": """public class BluetoothDevice {
        private final String name;
        public BluetoothDevice(String name) { this.name = name; }
        public String getName() { return name; }
        public String getAddress() { return "00:01:02:03:04:05"; }
    }""",
    "android.bluetooth.BluetoothManager": """public class BluetoothManager {
        public BluetoothAdapter getAdapter() { return new BluetoothAdapter(); }
    }""",
    "android.bluetooth.BluetoothAdapter": """public class BluetoothAdapter {
        public static BluetoothProfile host;
        public static BluetoothProfile.ServiceListener listener;
        public static int released;
        public boolean isEnabled() { return true; }
        public boolean getProfileProxy(android.content.Context context, BluetoothProfile.ServiceListener l, int id) {
            assert id == 4;
            listener = l;
            if (host != null) l.onServiceConnected(id, host);
            return true;
        }
        public void closeProfileProxy(int id, BluetoothProfile p) { assert id == 4 && p != null; released++; }
    }""",
    "org.lsposed.hiddenapibypass.HiddenApiBypass": """public class HiddenApiBypass {
        public static java.lang.reflect.Method[] getDeclaredMethods(Class<?> c) { return c.getDeclaredMethods(); }
    }""",
}

CHECK = r"""
package cn.home.streamgateway;
import android.bluetooth.*;
import android.content.Context;
import android.view.InputDevice;
import java.util.*;
import java.io.IOException;

public class Check {
    static class Profile implements BluetoothProfile {
        final List<BluetoothDevice> devices = new ArrayList<>();
        Profile(String name) { devices.add(new BluetoothDevice(name)); }
        public List<BluetoothDevice> getConnectedDevices() { return devices; }
    }
    static class MainHost extends Profile {
        int raw, hex;
        boolean reject;
        MainHost() { super("DualSense Wireless Controller"); }
        public boolean sendData(BluetoothDevice d, byte[] b) {
            raw++;
            assert b.length == 78;
            b[0] = 0; // A rejected overload must not affect the other one.
            return false;
        }
        public boolean sendData(BluetoothDevice d, String s) {
            hex++;
            assert s.length() == 156 && s.startsWith("31FF") && s.endsWith("AC");
            return !reject;
        }
        public boolean setReport(BluetoothDevice d, int type, String s) {
            throw new AssertionError("setReport must never mask a failing sendData");
        }
    }
    static class LegacyHost extends Profile {
        int writes;
        LegacyHost() { super("DualSense Edge Wireless Controller"); }
        public boolean setReport(BluetoothDevice d, byte type, byte[] b) {
            assert type == 2 && b[0] == 0x31 && b.length == 78;
            writes++;
            return true;
        }
    }
    interface Action { void run() throws IOException; }
    static void fails(Action a) {
        try { a.run(); throw new AssertionError("expected failure"); }
        catch (IOException e) {
            assert !e.getMessage().contains("00:01:02") && e.getCause() == null;
        }
    }
    public static void main(String[] args) throws IOException {
        Context context = new Context();
        MainHost host = new MainHost();
        BluetoothAdapter.host = host;
        byte[] report = new byte[78];
        report[0] = 0x31; report[1] = -1; report[77] = (byte)0xac;

        DualSenseBluetooth link = new DualSenseBluetooth(context);
        link.open();
        assert link.name().equals("DualSense");
        fails(() -> link.send(new byte[77]));
        link.send(report);
        link.send(report);
        assert host.raw == 1 && host.hex == 2;
        host.reject = true;
        fails(() -> link.send(report));
        context.permission = -1;
        fails(() -> link.send(report));
        context.permission = 0;
        host.devices.set(0, new BluetoothDevice("DualSense Wireless Controller"));
        fails(() -> link.send(report)); // cannot silently switch pads
        assert host.raw == 2 && host.hex == 3;
        link.close();
        link.close();
        assert BluetoothAdapter.released == 1;
        fails(() -> link.send(report));

        InputDevice.vendor = 1;
        fails(new DualSenseBluetooth(context)::open);
        InputDevice.vendor = 0x054c;
        InputDevice.description = "bluetooth:00:01:02:03:04:FF";
        fails(new DualSenseBluetooth(context)::open);
        InputDevice.description = "00:01:02:03:04:FF";
        fails(new DualSenseBluetooth(context)::open);
        InputDevice.description = "";
        host.devices.add(new BluetoothDevice("DualSense Edge Wireless Controller"));
        fails(new DualSenseBluetooth(context)::open);
        host.devices.clear();
        host.devices.add(new BluetoothDevice("Wireless Controller"));
        fails(new DualSenseBluetooth(context)::open);
        InputDevice.description = "00:01:02:03:04:05";
        try (DualSenseBluetooth namedByAddress = new DualSenseBluetooth(context)) {
            namedByAddress.open();
        }
        InputDevice.description = "";

        InputDevice.product = 0x0df2;
        LegacyHost legacy = new LegacyHost();
        BluetoothAdapter.host = legacy;
        try (DualSenseBluetooth edge = new DualSenseBluetooth(context)) {
            edge.open();
            assert edge.name().equals("DualSense Edge");
            edge.send(report);
            BluetoothAdapter.listener.onServiceDisconnected(4);
            fails(() -> edge.send(report));
            assert legacy.writes == 1;
        }
        BluetoothAdapter.host = null;
        int previous = BluetoothAdapter.released;
        Thread.currentThread().interrupt();
        fails(new DualSenseBluetooth(context)::open);
        assert Thread.interrupted();
        BluetoothAdapter.listener.onServiceConnected(4, host);
        assert BluetoothAdapter.released == previous + 1;
    }
}
"""


class DualSenseBluetoothTest(unittest.TestCase):
    def test_transport(self):
        path = os.environ.get("PATH", "")
        if os.environ.get("JAVA_HOME"):
            path = str(Path(os.environ["JAVA_HOME"]) / "bin") + os.pathsep + path
        javac, java = (shutil.which(tool, path=path) for tool in ("javac", "java"))
        if not javac or not java:
            self.skipTest("JDK required for Bluetooth transport tests")
        with tempfile.TemporaryDirectory() as tmp:
            sources = [str(SOURCE), str(SOURCE.with_name("TriggerPulse.java")),
                       str(SOURCE.with_name("DualSenseReport.java"))]
            for name, stub in STUBS.items():
                package, cls = name.rsplit(".", 1)
                src = Path(tmp, cls + ".java")
                src.write_text(f"package {package};\n{stub}", encoding="utf-8")
                sources.append(str(src))
            check = Path(tmp, "Check.java")
            check.write_text(CHECK, encoding="utf-8")
            subprocess.run([javac, "-proc:none", "-encoding", "UTF-8", "-d", tmp, *sources, str(check)],
                           check=True, timeout=30)
            subprocess.run([java, "-ea", "-cp", tmp, "cn.home.streamgateway.Check"], check=True, timeout=15)
