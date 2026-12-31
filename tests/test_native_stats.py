"""Run the actual packet counter on synthetic RTP sequences, with no network."""
import ctypes
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import threading
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'android'))
import native_stats as native


class ControllerBatching(unittest.TestCase):
    def test_mask_change_breaks_batch_even_when_both_packets_are_neutral(self):
        with ZipFile(native.SOURCE) as z:
            original = z.read(native.PREFIX + 'moonlight-common-c/src/InputStream.c').decode()
        patched = native._patch_input(original)
        # A neutral controller removal and a new arrival can have identical buttons.
        # Both must survive until the native sender dequeues them.
        start = patched.index('holder = currentQueuedControllerPacket[controllerNumber];')
        batch = patched[start:patched.index('if (!holder) {', start)]
        self.assertIn('if (holder->packet.multiController.activeGamepadMask != LE16(activeGamepadMask) ||', batch)
        self.assertIn('holder->packet.multiController.buttonFlags != LE16((short)buttonFlags) ||', batch)
        self.assertIn('holder->packet.multiController.buttonFlags2 !=', batch)
        self.assertIn('holder = NULL;', batch)
        for unexpected in (patched, original + original):
            with self.assertRaises(ValueError):
                native._patch_input(unexpected)


class VideoHooks(unittest.TestCase):
    def test_authenticated_before_observing_and_before_fec(self):
        with ZipFile(native.SOURCE) as z:
            original = z.read(native.PREFIX + 'moonlight-common-c/src/VideoStream.c').decode()
        patched = native._patch(original)
        hooks = ('videoStatsStart();', 'videoStatsStop();', 'PltDecryptMessage(',
                 'packet->sequenceNumber = BE16(', 'videoStatsObserve(packet->sequenceNumber);',
                 'if (discardOld) continue;', 'RtpvAddPacket(')
        for hook in hooks:
            self.assertEqual(patched.count(hook), 1)
        offsets = [patched.index(hook) for hook in hooks[2:]]
        self.assertEqual(offsets, sorted(offsets))
        self.assertIn(native.SYMBOL, patched)
        with self.assertRaises(ValueError):
            native._patch(patched)


@unittest.skipUnless(sys.platform == 'win32' and ctypes.sizeof(ctypes.c_void_p) == 8,
                     'Windows x64 NDK host required')
class VideoPackets(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tools = ROOT.parent / '串流项目/build/android-tools'
        if not (tools / 'ndk-r28c.zip').is_file():
            raise unittest.SkipTest('offline Android NDK r28c not installed')
        ndk = native._toolchain(tools) / 'bin'
        tmp = tempfile.TemporaryDirectory(dir=ROOT / 'runtime/android-native')
        cls.addClassCleanup(tmp.cleanup)
        work = Path(tmp.name)
        wrapper = work / 'wrapper.c'
        # The NDK stdatomic.h includes Bionic-only sys/types.h. Use its same
        # Clang C11 intrinsics on the freestanding Windows test target.
        (work / 'stdatomic.h').write_text('''
#define atomic_store_explicit __c11_atomic_store
#define atomic_load_explicit __c11_atomic_load
#define memory_order_relaxed __ATOMIC_RELAXED
''', encoding='ascii')
        wrapper.write_text('''
#include "packet_stats.h"
__declspec(dllexport) void start(void) { videoStatsStart(); }
__declspec(dllexport) void end(void) { videoStatsStop(); }
__declspec(dllexport) void observe(uint16_t seq) { videoStatsObserve(seq); }
__declspec(dllexport) uint64_t snapshot(void) { return videoStatsRead(); }
''', encoding='ascii')
        # The same NDK clang can target the test machine. No system SDK,
        # external C runtime, Java, Android emulator or shared library install.
        subprocess.run([ndk / 'clang.exe', '--target=x86_64-pc-windows-msvc', '-ffreestanding',
                        '-O2', '-I.', '-I', ROOT / 'android', '-c', wrapper, '-o', 'wrapper.obj'],
                       cwd=work, check=True)
        subprocess.run([ndk / 'ld.lld.exe', '-flavor', 'link', '/dll', '/noentry',
                        '/nodefaultlib', '/out:stats.dll', 'wrapper.obj'], cwd=work, check=True)
        cls.api = ctypes.CDLL(str(work / 'stats.dll'))
        from _ctypes import FreeLibrary
        cls.addClassCleanup(FreeLibrary, cls.api._handle)
        cls.api.observe.argtypes = [ctypes.c_uint16]
        cls.api.snapshot.restype = ctypes.c_uint64
        for func in (cls.api.start, cls.api.end, cls.api.observe):
            func.restype = None
        if cls.api.snapshot() != (1 << 64) - 1:
            raise AssertionError('uninitialized counter was exposed')

    def setUp(self):
        self.api.start()
        self.addCleanup(self.api.end)

    def feed(self, values):
        for value in values:
            self.api.observe(value)

    def counts(self):
        return divmod(self.api.snapshot(), 1 << 32)

    def test_session_reset(self):
        self.feed([57, 58, 59])
        self.assertEqual(self.counts(), (3, 0))
        self.api.end()
        self.assertEqual(self.api.snapshot(), (1 << 64) - 1)
        self.api.start()
        self.assertEqual(self.counts(), (0, 0))
        self.feed([10, 12, 13])
        self.assertEqual(self.counts(), (1, 0))
        self.api.end()
        self.api.start()
        self.feed([11])
        self.assertEqual(self.counts(), (1, 0))

    def test_out_of_order_duplicates_and_rollover(self):
        self.feed([65534, 65534, 0, 1, 1, 0])
        self.assertEqual(self.counts(), (1, 0))
        self.feed([65535, 65534, 0, 1, 2])
        self.assertEqual(self.counts(), (5, 0))

    def test_reordering_limit_and_very_late_packets(self):
        self.feed([0, *range(2, 129)])
        self.assertEqual(self.counts(), (1, 0))
        self.feed([1])
        self.assertEqual(self.counts(), (129, 0))
        self.feed(range(130, 258))
        self.assertEqual(self.counts(), (258, 1))
        self.feed([129, 129, 254, 255])
        self.assertEqual(self.counts(), (258, 1))

    def test_loss_burst_and_multiple_wraps(self):
        self.feed([0, 10000, *range(10001, 10129)])
        self.assertEqual(self.counts(), (10129, 9999))
        rng = random.Random(3)
        self.api.start()
        self.feed([0])
        lost = 0
        for start in range(1, 150001, 50):
            seq = list(range(start, start + 50))
            rng.shuffle(seq)
            self.feed(seq[2:] + seq[-6:])
            lost += 2
        self.feed(range(150001, 150200))
        self.assertEqual(self.counts(), (150200, lost))

    def test_snapshot_is_consistent_during_session_changes(self):
        def writer():
            for _ in range(50):
                self.api.start()
                self.feed([0, *range(2, 130)])
                self.api.end()

        worker = threading.Thread(target=writer)
        worker.start()
        try:
            while worker.is_alive():
                self.assertIn(self.api.snapshot(), {0, 1 << 32, (130 << 32) | 1, (1 << 64) - 1})
        finally:
            worker.join()


if __name__ == '__main__':
    unittest.main()
