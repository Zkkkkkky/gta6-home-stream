package com.limelight;

import android.content.Context;
import android.opengl.EGL14;
import android.opengl.EGLConfig;
import android.opengl.EGLContext;
import android.opengl.EGLDisplay;
import android.opengl.EGLSurface;
import android.opengl.GLES20;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;

import com.limelight.preferences.GlPreferences;

/**
 * Supply the GPU model normally collected in Moonlight's PC browser before the
 * settings screen or Game initializes MediaCodecHelper for the first time.
 */
public final class HomeRenderer {
    private static volatile boolean prepared;

    private HomeRenderer() {}

    /** Safe from an Activity. The optional continuation always runs on the UI thread. */
    public static void prepare(Context context, Runnable onReady) {
        Context app = context.getApplicationContext();
        if (prepared) {
            finish(onReady);
            return;
        }
        new Thread(() -> {
            ensureReady(app);
            finish(onReady);
        }, "HomeRenderer").start();
    }

    private static void finish(Runnable onReady) {
        if (onReady != null) new Handler(Looper.getMainLooper()).post(onReady);
    }

    // Worker threads only. The lock also prevents racing the startup prefetch.
    static synchronized void ensureReady(Context context) {
        if (prepared) return;
        try {
            GlPreferences prefs = GlPreferences.readPreferences(context);
            if (Build.FINGERPRINT.equals(prefs.savedFingerprint) && !prefs.glRenderer.isEmpty()) return;
            String name = probe();
            if (name != null && !name.trim().isEmpty()) {
                prefs.glRenderer = name;
                prefs.savedFingerprint = Build.FINGERPRINT;
                prefs.writePreferences();
            }
        } catch (RuntimeException | LinkageError unavailable) {
            // Some drivers reject offscreen EGL. Keep Moonlight's normal fallback
            // and try again on the next process start, without caching a guess.
            LimeLog.warning("GPU identification unavailable; retaining default decoder selection");
        } finally {
            prepared = true;
        }
    }

    private static String probe() {
        EGLDisplay display = EGL14.eglGetDisplay(EGL14.EGL_DEFAULT_DISPLAY);
        if (EGL14.EGL_NO_DISPLAY.equals(display)) return null;
        int[] version = new int[2];
        if (!EGL14.eglInitialize(display, version, 0, version, 1)) return null;
        EGLContext context = EGL14.EGL_NO_CONTEXT;
        EGLSurface surface = EGL14.EGL_NO_SURFACE;
        boolean bound = false;
        try {
            int[] attributes = {
                    EGL14.EGL_SURFACE_TYPE, EGL14.EGL_PBUFFER_BIT,
                    EGL14.EGL_RENDERABLE_TYPE, EGL14.EGL_OPENGL_ES2_BIT,
                    EGL14.EGL_NONE
            };
            EGLConfig[] configs = new EGLConfig[1];
            int[] count = new int[1];
            if (!EGL14.eglChooseConfig(display, attributes, 0, configs, 0, 1, count, 0)
                    || count[0] == 0 || configs[0] == null) return null;
            context = EGL14.eglCreateContext(display, configs[0], EGL14.EGL_NO_CONTEXT,
                    new int[]{EGL14.EGL_CONTEXT_CLIENT_VERSION, 2, EGL14.EGL_NONE}, 0);
            if (EGL14.EGL_NO_CONTEXT.equals(context)) return null;
            surface = EGL14.eglCreatePbufferSurface(display, configs[0],
                    new int[]{EGL14.EGL_WIDTH, 1, EGL14.EGL_HEIGHT, 1, EGL14.EGL_NONE}, 0);
            if (EGL14.EGL_NO_SURFACE.equals(surface)) return null;
            bound = EGL14.eglMakeCurrent(display, surface, surface, context);
            return bound ? GLES20.glGetString(GLES20.GL_RENDERER) : null;
        } finally {
            if (bound) {
                EGL14.eglMakeCurrent(display, EGL14.EGL_NO_SURFACE,
                        EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_CONTEXT);
            }
            if (!EGL14.EGL_NO_SURFACE.equals(surface)) EGL14.eglDestroySurface(display, surface);
            if (!EGL14.EGL_NO_CONTEXT.equals(context)) EGL14.eglDestroyContext(display, context);
            EGL14.eglTerminate(display);
            EGL14.eglReleaseThread();
        }
    }
}
