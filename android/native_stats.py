"""Offline Android build for the pinned Moonlight core and video RTP counters."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from zipfile import ZipFile
import patch_triggers


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'source/moonlight-android-12.2-full.zip'
SOURCE_SHA = 'dca80dba4cee4ca40788c6eb20077df5724f53120ad9dc0c21175335becfb052'
NDK_SHA = '6bec98ac2354d8a919760889a1a41d020132e5e8cfa1b1fe51610a72c36a466b'
PREFIX = 'moonlight-android-12.2/app/src/main/jni/moonlight-core/'
LLVM = 'android-ndk-r28c/toolchains/llvm/prebuilt/windows-x86_64/'
CPU = 'android-ndk-r28c/sources/android/cpufeatures/'
TARGETS = {'arm64-v8a': 'aarch64-linux-android', 'armeabi-v7a': 'armv7a-linux-androideabi',
           'x86': 'i686-linux-android', 'x86_64': 'x86_64-linux-android'}
SYMBOL = 'Java_com_limelight_RemoteStats_packetStats'


def _verified(path, expected):
    with path.open('rb') as f:
        if hashlib.file_digest(f, 'sha256').hexdigest() != expected:
            raise ValueError('Unexpected SHA-256: ' + str(path))
    return ZipFile(path)


def _write(root, name, data):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _needed(name):
    if name in ('bin/clang.exe', 'bin/ld.lld.exe', 'bin/llvm-readelf.exe',
                'bin/libwinpthread-1.dll', 'bin/libxml2.dll'):
        return True
    if name.endswith(('/libatomic.a', '/libunwind.a')):
        return True
    if name.startswith(('lib/clang/19/include/', 'lib/clang/19/lib/linux/libclang_rt.builtins-',
                        'sysroot/usr/include/')):
        return True
    return bool(re.fullmatch(r'sysroot/usr/lib/(?:aarch64|arm|i686|x86_64)-linux-android(?:eabi)?/'
                             r'(?:21/[^/]+|[^/]+\.a)', name))


def _toolchain(tools):
    """Extract just the C toolchain, API 21 stubs and NDK cpufeatures privately."""
    cache = ROOT / 'runtime/android-native'
    dest = cache / ('ndk-r28c-' + NDK_SHA[:12])
    if dest.is_dir():
        return dest
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache) as temp:
        work = Path(temp) / 'tools'
        with _verified(tools / 'ndk-r28c.zip', NDK_SHA) as z:
            for item in z.infolist():
                key = item.filename
                if item.is_dir():
                    continue
                if key.startswith(LLVM) and _needed(key[len(LLVM):]):
                    _write(work, key[len(LLVM):], z.read(item))
                if key in (CPU + 'cpu-features.c', CPU + 'cpu-features.h'):
                    _write(work, 'cpu/' + key[len(CPU):], z.read(item))
        try:
            work.rename(dest)
        except FileExistsError:
            pass  # A concurrent build published the identical complete directory.
    return dest


def _patch(text):
    """Observe authenticated UDP packets before recovery and queue filtering."""
    def once(old, new):
        nonlocal text
        if text.count(old) != 1:
            raise ValueError('Unexpected VideoStream.c: ' + old)
        text = text.replace(old, new)

    once('#include "Limelight-internal.h"', '''#include "Limelight-internal.h"
#include "packet_stats.h"
#include <jni.h>

JNIEXPORT jlong JNICALL
Java_com_limelight_RemoteStats_packetStats(JNIEnv* env, jclass clazz) {
    return (jlong)videoStatsRead();
}''')
    once('void initializeVideoStream(void) {', 'void initializeVideoStream(void) {\n    videoStatsStart();')
    once('void destroyVideoStream(void) {', 'void destroyVideoStream(void) {\n    videoStatsStop();')
    # Upstream skips late encrypted shards (including perfectly good parity)
    # before decryption. Keep the same discard decision, but apply it only
    # after authenticating and observing their RTP sequence number.
    start = text.index('            // If this frame is below our current frame number')
    end = text.index('            if (!PltDecryptMessage', start)
    once(text[start:end], '''            discardOld = encHeader->frameNumber &&
                         LE32(encHeader->frameNumber) < RtpvGetCurrentFrameNumber(&rtpQueue);

''')
    once('        PRTP_PACKET packet;', '        PRTP_PACKET packet;\n        bool discardOld = false;')
    before = '        queueStatus = RtpvAddPacket('
    once(before, '''        if ((packet->header & FLAG_EXTENSION) &&
            err >= (int)(sizeof(RTP_PACKET) + 4 + sizeof(NV_VIDEO_PACKET))) {
            videoStatsObserve(packet->sequenceNumber);
        }
        if (discardOld) continue;

''' + before)
    return text


def _patch_input(text):
    """Do not merge a slot removal with the neutral state following a new arrival."""
    before = '        if (holder->packet.multiController.buttonFlags != LE16((short)buttonFlags) ||'
    if text.count(before) != 1:
        raise ValueError('Unexpected controller batching logic in InputStream.c')
    return text.replace(before, '''        if (holder->packet.multiController.activeGamepadMask != LE16(activeGamepadMask) ||
            holder->packet.multiController.buttonFlags != LE16((short)buttonFlags) ||''')


def _sources(core):
    with _verified(SOURCE, SOURCE_SHA) as z:
        for item in z.infolist():
            if item.filename.startswith(PREFIX) and not item.is_dir():
                name = item.filename[len(PREFIX):]
                if name.endswith(('.c', '.h', '.a', '.inc', '.mk', '.inl')):
                    _write(core, name, z.read(item))
    video = core / 'moonlight-common-c/src/VideoStream.c'
    inputs = video.with_name('InputStream.c')
    inputs.write_text(_patch_input(inputs.read_text(encoding='utf8')), encoding='utf8', newline='\n')
    patch_triggers.apply_native(core)
    video.write_text(_patch(video.read_text(encoding='utf8')), encoding='utf8', newline='\n')
    shutil.copyfile(Path(__file__).with_name('packet_stats.h'), video.with_name('packet_stats.h'))
    make = (core / 'Android.mk').read_text(encoding='utf8')
    return re.findall(r'[\w./-]+\.c\b', make.split('LOCAL_SRC_FILES :=')[1].split('LOCAL_C_INCLUDES')[0])


def _compile(ndk, core, sources, abi):
    work = core.parent / abi
    work.mkdir(exist_ok=True)
    lib = work / 'libmoonlight-core.so'
    env = dict(os.environ, TMP=str(work), TEMP=str(work), TMPDIR=str(work))
    # Mirror upstream Android.mk. Invoke clang directly so spaces and non-ASCII
    # parent directories are passed through CreateProcess without make/cmd.
    flags = ['--target=' + TARGETS[abi] + '21', '-shared', '-fPIC', '-O2', '-DNDEBUG',
             '-ffunction-sections', '-fdata-sections', '-fstack-protector-strong',
             '-D_FORTIFY_SOURCE=2', '-DHAS_SOCKLEN_T=1', '-DLC_ANDROID', '-DHAVE_CLOCK_GETTIME=1',
             '-Imoonlight-common-c/enet/include', '-Imoonlight-common-c/nanors/deps/obl',
             '-Imoonlight-common-c/nanors', '-Imoonlight-common-c/src',
             '-Iopus/include', '-Iopenssl/include', '-I' + str(ndk / 'cpu')]
    if abi == 'arm64-v8a':
        flags.append('-mbranch-protection=standard')
    if abi == 'armeabi-v7a':
        flags.extend(['-mthumb', '-mfpu=neon'])
    subprocess.run([ndk / 'bin/clang.exe', *flags, *sources, ndk / 'cpu/cpu-features.c',
                    f'opus/{abi}/libopus.a', f'openssl/{abi}/libcrypto.a',
                    '-llog', '-lm', '-ldl', '-latomic', '-Wl,-soname,libmoonlight-core.so',
                    '-Wl,-z,relro,-z,now,-z,max-page-size=16384,--no-undefined,--gc-sections',
                    '-Wl,--exclude-libs,ALL,--build-id=sha1,-s', '-o', lib],
                   cwd=core, env=env, check=True)
    symbols = subprocess.check_output([ndk / 'bin/llvm-readelf.exe', '--dyn-syms', '--wide', lib])
    if SYMBOL.encode() not in symbols or b'Java_com_limelight_nvstream_jni_MoonBridge_startConnection' not in symbols:
        raise ValueError(f'Missing JNI exports for {abi}')
    return lib


def build(stage: Path, tools: Path) -> dict[str, Path]:
    ndk = _toolchain(tools.resolve())
    core = stage.resolve() / 'native/core'
    sources = _sources(core)
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {abi: pool.submit(_compile, ndk, core, sources, abi) for abi in TARGETS}
        return {abi: job.result() for abi, job in jobs.items()}
