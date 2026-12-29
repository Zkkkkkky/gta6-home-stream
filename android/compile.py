"""Prepare a single, unaligned APK from Java sources and official Moonlight JNI libs."""

import hashlib
import ipaddress
from pathlib import Path
import shutil
import subprocess
import sys
from zipfile import ZIP_DEFLATED, ZipFile


CACHE = Path('runtime/upstream')
DEPS = Path('runtime/android-deps')
ID = 'cn.home.streamgateway'
ABI = ('armeabi-v7a', 'arm64-v8a', 'x86', 'x86_64')


def run(*args):
    subprocess.run([str(arg) for arg in args], check=True)


def digest(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def pinned(filename, checksum, url):
    path = CACHE / filename
    if not path.exists():
        run('curl.exe', '-fLsS', '--retry', '2', '--proto', '=https', '-o', path, url)
    if digest(path) != checksum:
        raise ValueError('SHA-256 mismatch: ' + str(path))
    return path


def sdk_file(target, checksum, archive, archive_hash, member):
    path = CACHE / target
    if not path.exists():
        source = pinned(archive, archive_hash, 'https://dl.google.com/android/repository/' + archive)
        with ZipFile(source) as bundle:
            path.write_bytes(bundle.read('android-37.0/' + member))
    if digest(path) != checksum:
        raise ValueError('Unexpected SDK file: ' + str(path))
    return path


def inputs():
    CACHE.mkdir(parents=True, exist_ok=True)
    platform = sdk_file('android-37.jar',
        'bf1b4387cc7ca94fc6ef684f040d9d16fbf16248e181819f020736ea2053f177',
        'platform-37.0_r02.zip',
        '840b23e827f96e64aea4c89a1194aac3dc5f6bad37edb231c5c795d890330e8d', 'android.jar')
    d8 = sdk_file('d8-37.jar',
        'a26ee56252adcff6752c379ae255a0ad538ebec60189e078ec6855487107637d',
        'build-tools_r37_windows.zip',
        '68075aa319ed8a01cf1a565ed1e61a3c1a801dd49191c35851248dc293c33b1a', 'lib/d8.jar')
    native = pinned('Moonlight-12.2.apk',
        'a871f6190365386ef3ac5722a016d4da015ee1555631ec257f6e5dc3f4a45fe0',
        'https://github.com/moonlight-stream/moonlight-android/releases/download/v12.2/app-nonRoot-release.apk')
    src = pinned('moonlight-android-12.2.zip',
        'deecec113ec149f13c823022f89807b18495f30b141851d66fe8d3dc9a348d4f',
        'https://codeload.github.com/moonlight-stream/moonlight-android/zip/refs/tags/v12.2')
    run(sys.executable, 'android/fetch-deps.py')
    return platform, d8, native, src


def prepare_sources(stage, source_zip, remote_host=''):
    # Copy only the two inputs from the verified upstream archive, without
    # touching the shared source tree or allowing any stale classes into D8.
    prefix = 'moonlight-android-12.2/app/src/main/'
    with ZipFile(source_zip) as bundle:
        for entry in bundle.infolist():
            if entry.is_dir() or not entry.filename.startswith((prefix+'java/', prefix+'res/')):
                continue
            relative = entry.filename.removeprefix(prefix)
            if relative == 'res/drawable/app_icon.png':
                # Home supplies drawable/app_icon as a vector XML.
                continue
            local = CACHE / entry.filename
            data = bundle.read(entry)
            if local.is_file() and local.read_bytes() != data:
                raise ValueError('Upstream files must stay pristine. Use android/overlay: ' + relative)
            out = stage / relative
            out.parent.mkdir(exist_ok=True, parents=True)
            out.write_bytes(data)
    java = stage / 'java'
    if Path('android/overlay/java').is_dir():
        shutil.copytree('android/overlay/java', java, dirs_exist_ok=True)
    if Path('android/patch_moonlight.py').is_file():
        run(sys.executable, 'android/patch_moonlight.py', java)
    shutil.copytree('android/src', java, dirs_exist_ok=True)
    (java / 'com/limelight/BuildConfig.java').write_text(
        'package com.limelight; public final class BuildConfig {'
        f'public static final String REMOTE_HOST = "{remote_host}";'
        f'public static final String APPLICATION_ID = "{ID}";'
        'public static final boolean DEBUG = false, ROOT_BUILD = false; }', encoding='utf-8')
    shutil.copytree(DEPS / 'res', stage / 'res', dirs_exist_ok=True)
    shutil.copytree('android/res', stage / 'res', dirs_exist_ok=True)
    shutil.copytree(DEPS / 'assets', stage / 'assets')
    if Path('android/assets').is_dir():
        shutil.copytree('android/assets', stage / 'assets', dirs_exist_ok=True)
    for name in ('NOTICE.txt', 'LICENSE'):
        shutil.copyfile(Path('android') / name, stage / 'assets' / name)


def compile_apk(stage, jdk, sdk, remote_host=''):
    if remote_host and ipaddress.IPv4Address(remote_host) not in ipaddress.ip_network('100.64.0.0/10'):
        raise ValueError('Expected a Tailscale IPv4 address')
    platform, d8, native, source_zip = inputs()
    prepare_sources(stage, source_zip, remote_host)
    aapt = sdk / 'aapt2.exe'
    run(aapt, 'compile', '--dir', stage / 'res', '-o', stage / 'resources.zip')
    run(aapt, 'link', '--manifest', 'android/AndroidManifest.xml', '-I', platform,
        '--rename-manifest-package', ID, '--extra-packages', 'androidx.startup',
        '--java', stage / 'gen', '--min-sdk-version', '30', '--target-sdk-version', '35',
        '-A', stage / 'assets', '-o', stage / 'base.apk', stage / 'resources.zip')
    jars = sorted(DEPS.glob('*.jar'))
    files = sorted(stage.rglob('*.java'))
    source_list = stage / 'sources.txt'
    source_list.write_text(''.join(f'"{file.as_posix()}"\n' for file in files), encoding='utf-8')
    run(jdk / 'javac.exe', '-J-Duser.language=en', '-encoding', 'UTF-8', '--release', '17',
        '-proc:none', '-XDstringConcat=inline', '-classpath',
        ';'.join(map(str, [platform, sdk / 'core-lambda-stubs.jar', *jars])),
        '-d', stage / 'classes', '@' + str(source_list))
    run(jdk / 'jar.exe', 'cf', stage / 'app.jar', '-C', stage / 'classes', '.')
    run(jdk / 'java.exe', '-Xmx2g', '-cp', d8, 'com.android.tools.r8.D8', '--release',
        '--min-api', '30', '--lib', platform, '--output', stage / 'dex', stage / 'app.jar', *jars)
    with ZipFile(stage / 'base.apk', 'a') as apk:
        for dex in (stage / 'dex').glob('classes*.dex'):
            apk.write(dex, dex.name)
        with ZipFile(native) as original:
            for abi in ABI:
                name = f'lib/{abi}/libmoonlight-core.so'
                apk.writestr(name, original.read(name), compress_type=ZIP_DEFLATED)
        for lib in jars:
            with ZipFile(lib) as dependency:
                for item in dependency.infolist():
                    name = item.filename
                    if item.is_dir() or name.endswith('.class'):
                        continue
                    if name.startswith('META-INF/') and not name.startswith('META-INF/services/'):
                        continue
                    apk.writestr(name, dependency.read(item), compress_type=ZIP_DEFLATED)
        names = set(apk.namelist())
        required = {'classes.dex', 'assets/NOTICE.txt', 'assets/LICENSE', 'assets/PublicSuffixDatabase.list'}
        if not required.issubset(names) or any(n.endswith('.apk') for n in names):
            raise ValueError('Incomplete or nested APK')


if __name__ == '__main__':
    compile_apk(*map(Path, sys.argv[1:4]), *sys.argv[4:])
