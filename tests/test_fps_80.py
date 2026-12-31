"""Run the staged Moonlight FPS selector and data saver with fake displays."""

from pathlib import Path
import shutil
import subprocess
import unittest

if __package__:
    from . import test_remote_patch as overlay
else:
    import test_remote_patch as overlay


class FrameRateTests(unittest.TestCase):
    def test_display_choices_and_session_caps(self):
        java = shutil.which("java") or overlay.ROOT.parent / "串流项目/build/android-tools/jdk-17.0.21.1+2/bin/java.exe"
        if not Path(java).is_file():
            self.skipTest("JDK 17 required")
        # Reuse the existing offline staging fixture, with its own cleanup stack.
        class Staged(overlay.RemotePatchTests):
            pass

        self.addCleanup(Staged.doClassCleanups)
        Staged.setUpClass()
        prefs = (Staged.stage / "com/limelight/preferences/StreamSettings.java").read_text(encoding="utf-8")
        game = Staged.game
        methods = prefs[prefs.index("private void setValue("):prefs.index("private void addNativeResolutionEntry(")]
        methods += prefs[prefs.index("private void addNativeFrameRateEntry("):
                         prefs.index("private void resetBitrateToDefault(")]
        start = prefs.index("}", prefs.rindex("addNativeResolutionEntries(width, height, false);")) + 1
        choices = prefs[start:prefs.index("// Android L introduces", start)]
        saver = game[game.index("if (remoteStream &&"):game.index("if (remoteStream) {\n            boolean adaptive")]
        test = Staged.stage / "SettingsFragment.java"
        test.write_text(HARNESS.replace("/*METHODS*/", methods).replace("/*CHOICES*/", choices)
                        .replace("/*SAVER*/", saver), encoding="utf-8")
        subprocess.run([str(java), "-ea", "-Dfile.encoding=UTF-8", "--source", "17", str(test)],
                       check=True, timeout=20)


HARNESS = """
import java.util.*;

class SettingsFragment {
    static class ListPreference {
        CharSequence[] values = {"30", "60", "90", "120"}, entries = values.clone();
        String value = "60";
        CharSequence[] getEntryValues() { return values; }
        CharSequence[] getEntries() { return entries; }
        void setEntryValues(CharSequence[] a) { values = a; }
        void setEntries(CharSequence[] a) { entries = a; }
        String getValue() { return value; }
        void setValue(String s) { value = s; }
        int findIndexOfValue(String s) { return Arrays.asList(values).indexOf(s); }
    }
    static class PreferenceConfiguration {
        static final String FPS_PREF_STRING = "list_fps";
        boolean unlockFps;
        static PreferenceConfiguration readPreferences(SettingsFragment screen) { return screen.config; }
    }
    static class R { static class string { static final String resolution_prefix_native = "Native", fps_suffix_fps = "FPS"; } }
    static class SharedPreferences {}
    static class PreferenceManager {
        static SharedPreferences getDefaultSharedPreferences(SettingsFragment screen) { return new SharedPreferences(); }
    }
    final ListPreference pref = new ListPreference();
    final PreferenceConfiguration config = new PreferenceConfiguration();
    boolean nativeFramerateShown, bitrateReset;
    SettingsFragment getActivity() { return this; }
    SettingsFragment getResources() { return this; }
    String getString(String name) { return name; }
    ListPreference findPreference(String key) { assert key.equals("list_fps"); return pref; }
    void resetBitrateToDefault(SharedPreferences p, String res, String fps) { bitrateReset = true; }
    /*METHODS*/
    void populate(float maxSupportedFps) {
        /*CHOICES*/
    }
    static void expect(float hz, boolean unlock, boolean nativeShown, String expected) {
        SettingsFragment screen = new SettingsFragment();
        screen.config.unlockFps = unlock;
        screen.populate(hz);
        ListPreference pref = screen.pref;
        assert String.join(" ", pref.values).equals(expected) : hz + " Hz " + Arrays.toString(pref.values);
        assert pref.entries.length == pref.values.length && pref.value.equals("60") && !screen.bitrateReset;
        int i = pref.findIndexOfValue("80");
        if (i >= 0) assert pref.entries[i].toString().contains("80");
        assert screen.nativeFramerateShown == nativeShown : hz;
    }
    int width = 1920, height = 1080, fps = 80, bitrate = 23000;
    boolean saver;
    SettingsFragment getIntent() { return this; }
    boolean getBooleanExtra(String key, boolean fallback) { return key.equals("remoteDataSaver") && saver; }
    void session(boolean remoteStream, boolean save) {
        saver = save;
        SettingsFragment prefConfig = this;
        /*SAVER*/
        if (remoteStream && save) assert fps == 60 && height == 720 && bitrate == 8000;
        else assert fps == 80 && height == 1080 && bitrate == 23000;
    }
    public static void main(String[] args) {
        expect(60, false, false, "30 60");
        expect(79.49f, false, true, "30 60 79");
        expect(79.5f, false, false, "30 60 80");
        expect(80, false, false, "30 60 80");
        expect(90, false, false, "30 60 80 90");
        expect(120, false, false, "30 60 80 90 120");
        expect(144, false, true, "30 60 80 90 120 144");
        expect(60, true, false, "30 60 80 90 120");
        SettingsFragment fast = new SettingsFragment();
        fast.populate(120);
        fast.pref.value = "80";
        fast.populate(120);
        assert fast.pref.value.equals("80") && !fast.bitrateReset;
        assert String.join(" ", fast.pref.values).equals("30 60 80 90 120");
        for (String saved : new String[]{"30", "80"}) {
            SettingsFragment slow = new SettingsFragment();
            slow.pref.value = saved;
            slow.populate(60);
            assert slow.pref.value.equals(saved.equals("80") ? "60" : saved);
            assert slow.bitrateReset == saved.equals("80");
        }
        new SettingsFragment().session(false, true);
        new SettingsFragment().session(true, false);
        new SettingsFragment().session(true, true);
    }
}
"""


if __name__ == "__main__":
    unittest.main()
