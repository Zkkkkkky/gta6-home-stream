package cn.home.streamgateway;

import java.io.IOException;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/** A single cancellable test. The deadline and final release do not rely on the UI thread. */
final class TriggerPulse {
    interface Pad extends AutoCloseable {
        void open() throws IOException;
        String name();
        void send(byte[] report) throws IOException;
        @Override void close();
    }

    interface Listener {
        void started(String pad);
        void finished(String error);
    }

    static final int DURATION_MS = 4000;
    private final CountDownLatch cancelled = new CountDownLatch(1);

    void stop() {
        cancelled.countDown();
    }

    void run(Pad pad, int mode, Listener listener) {
        String error = null;
        int sequence = 0;
        boolean attempted = false;
        try {
            if (cancelled.getCount() == 0) return;
            pad.open();
            if (cancelled.getCount() == 0) return;
            byte[] effect = DualSenseReport.build(mode, sequence++);
            attempted = true;
            pad.send(effect);
            if (mode != DualSenseReport.OFF && cancelled.getCount() != 0) {
                listener.started(pad.name());
                cancelled.await(DURATION_MS, TimeUnit.MILLISECONDS);
            }
        } catch (IOException e) {
            error = e.getMessage() == null || e.getMessage().isEmpty()
                    ? "蓝牙通信失败，请重新连接手柄。" : e.getMessage();
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        } catch (RuntimeException | LinkageError e) {
            error = "当前系统无法使用蓝牙扳机测试。";
        } finally {
            // A rejected send may still have reached the controller. Release both
            // triggers before dropping this exact proxy, even on pause or failure.
            if (attempted) {
                boolean released = false;
                for (int i = 0; i < 2 && !released; i++) {
                    try {
                        pad.send(DualSenseReport.build(DualSenseReport.OFF, sequence++));
                        released = true;
                    } catch (IOException | RuntimeException | LinkageError ignored) {}
                }
                if (!released) error = (error == null ? "" : error)
                        + "未能发送解除指令。如果仍有阻力，请断开手柄蓝牙再重连。";
            }
            try {
                pad.close();
            } catch (RuntimeException | LinkageError e) {
                if (error == null) error = "未能关闭蓝牙手柄服务，请断开手柄蓝牙再重连。";
            } finally {
                listener.finished(error);
            }
        }
    }
}
