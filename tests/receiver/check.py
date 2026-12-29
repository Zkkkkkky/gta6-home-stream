"""Check a local Sunshine stream using an isolated upstream Windows Moonlight client."""

import argparse
import ctypes
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import time
import zipfile
from ctypes import wintypes as wt
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / 'runtime' / 'receiver'
CLIENT = WORK / 'client'
EXE = CLIENT / 'Moonlight.exe'
URL = ('https://github.com/moonlight-stream/moonlight-qt/releases/download/'
       'v6.2.0/MoonlightPortable-x64-6.2.0.zip')
ARCHIVE_HASH = '6f91d268b41ed5ca8066d9d7578dc403b8db190991ff48f00b1700465f8f7ebf'
CLIENT_HASH = '2f2536a5670a9c3f2a2a9c5e9fb46dfd684ccd9721be8f2d5ac590b81b7cb0db'
SERVER = '127.0.0.1'


def verify(path, digest):
    with path.open('rb') as source:
        if hashlib.file_digest(source, 'sha256').hexdigest() != digest:
            raise RuntimeError(f'Unexpected SHA-256: {path.name}')


def prepare():
    WORK.mkdir(parents=True, exist_ok=True)
    archive = WORK / 'client.zip'
    if not archive.exists():
        subprocess.run(['curl.exe', '-fLsS', '--retry', '2', '--proto', '=https',
                        URL, '-o', str(archive)], check=True)
    verify(archive, ARCHIVE_HASH)
    if not EXE.exists():
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(CLIENT)


def launch(args, log, output=subprocess.DEVNULL):
    # The portable.dat lookup uses the process working directory.
    # Avoid mDNS, WAN reachability probes, Discord and controller-as-mouse.
    settings = CLIENT / 'Moonlight Game Streaming Project' / 'Moonlight.ini'
    settings.parent.mkdir(exist_ok=True)
    if not settings.exists():
        settings.write_text('[General]\nmdns=false\ndetectnetblocking=false\n'
                            'richpresence=false\ngamepadmouse=false\n', encoding='ascii')
    # A dummy audio sink prevents capturing Moonlight's own output in a loop.
    env = dict(os.environ, SDL_AUDIODRIVER='dummy', SDL_AUDIO_DRIVER='dummy',
               SDL_GAMECONTROLLER_IGNORE_DEVICES_EXCEPT='0xffff/0xfffe',
               SDL_GAMEPAD_IGNORE_DEVICES_EXCEPT='0xffff/0xfffe')
    if args[0] == 'stream':
        # This is a loopback decoder test. Do not open physical gamepads or
        # re-consume Sunshine's emulated controller in this very process.
        env.update(SDL_JOYSTICK_DIRECTINPUT='0', SDL_JOYSTICK_HIDAPI='0',
                   SDL_JOYSTICK_RAWINPUT='0', SDL_JOYSTICK_WGI='0',
                   SDL_JOYSTICK_GAMEINPUT='0', SDL_XINPUT_ENABLED='0')
    startup = subprocess.STARTUPINFO()
    startup.dwFlags = subprocess.STARTF_USESHOWWINDOW
    # QML activates the streaming page after its first exposed frame. SW_HIDE
    # can stall that transition until WM_CLOSE, before SDL even opens a window.
    startup.wShowWindow = 1 if args[0] == 'stream' else subprocess.SW_HIDE
    return subprocess.Popen([str(EXE), *args], cwd=CLIENT, env=env,
                            stdin=subprocess.DEVNULL, stdout=output, stderr=log,
                            startupinfo=startup)


def close_client(proc):
    """Close only windows belonging to our subprocess. Never tell Sunshine to quit."""
    if proc.poll() is not None:
        return
    user = ctypes.windll.user32
    user.GetWindowThreadProcessId.argtypes = (wt.HWND, ctypes.POINTER(wt.DWORD))
    user.PostMessageW.argtypes = (wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

    sdl, qt = [], []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def find_window(hwnd, _):
        owner = wt.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == proc.pid and proc.poll() is None:
            cls = ctypes.create_unicode_buffer(256)
            user.GetClassNameW(wt.HWND(hwnd), cls, len(cls))
            if cls.value.startswith('SDL'):
                sdl.append(hwnd)
            elif cls.value.startswith('Qt') and 'Window' in cls.value:
                qt.append(hwnd)
        return True

    # Close the SDL window first so the decoder can flush its final statistics.
    user.EnumWindows(find_window, 0)
    for hwnd in sdl or qt:
        if proc.poll() is None:
            user.PostMessageW(hwnd, 0x0010, 0, 0)
    try:
        proc.wait(timeout=7)
    except subprocess.TimeoutExpired:
        proc.terminate()
        proc.wait(timeout=5)
        raise RuntimeError('Moonlight test client did not close normally')


def xinput_slots():
    # Read-only. Do not create a test controller, press buttons or change state.
    state = ctypes.create_string_buffer(16)
    api = ctypes.windll.xinput1_4.XInputGetState
    return {i for i in range(4) if api(i, state) == 0}


def list_apps():
    with (WORK / 'list.log').open('wb') as log:
        proc = launch(['list', SERVER], log, subprocess.PIPE)
        try:
            output, _ = proc.communicate(timeout=36)
        finally:
            close_client(proc)
        if proc.returncode:
            raise RuntimeError('Could not list paired apps. Check runtime/receiver/list.log')
    apps = output.decode('utf-8', 'replace').strip().splitlines()
    print(json.dumps({'apps': apps}), flush=True)
    return apps


def pair():
    pin = f'{secrets.randbelow(10000):04d}'
    with (WORK / 'pair.log').open('wb') as log:
        proc = launch(['pair', SERVER, '--pin', pin], log)
        try:
            time.sleep(1)
            if proc.poll() is not None:
                raise RuntimeError('Client exited before pairing')
            result = subprocess.run(['pwsh', '-NoProfile', '-File', 'scripts/Pair.ps1',
                                     '-Pin', pin, '-Loopback', '-Name', 'LocalQtTest'],
                                    cwd=ROOT, timeout=25, capture_output=True)
            if result.returncode:
                raise RuntimeError('Host declined local test pairing. Check Sunshine log.')
            # Allow the client to persist its own paired host before closing its dialog.
            time.sleep(3)
        finally:
            close_client(proc)


def collect_stats(text):
    stats = {}
    for field, label in [('incoming_fps', 'Incoming frame rate from network'),
                         ('decoded_fps', 'Decoding frame rate'),
                         ('rendered_fps', 'Rendering frame rate'),
                         ('network_drop_pct', 'Frames dropped by your network connection'),
                         ('decode_ms', 'Average decoding time'),
                         ('jitter_drop_pct', 'Frames dropped due to network jitter')]:
        matches = re.findall(re.escape(label) + r': ([0-9.]+)', text)
        if matches:
            stats[field] = float(matches[-1])
    # v6.2.0 logs final stats after releasing the codec context. Use the
    # negotiated stream, never the local decoder's preflight probe.
    negotiated = re.findall(r'Video stream is (\d+x\d+)x(\d+) \(format (0x[0-9A-Fa-f]+)\)', text)
    if negotiated:
        size, fps, fmt = negotiated[-1]
        stats.update(size=size, target_fps=int(fps),
                     codec={0x0001: 'H.264', 0x0100: 'HEVC'}.get(int(fmt, 16), fmt))
    stats['stereo_decoder'] = 'Audio stream has 2 channels' in text
    stats['dummy_sink'] = 'SDL audio driver: dummy' in text
    return stats


def valid_stream(stats, codec):
    return (stats.get('rendered_fps', 0) > 0 and stats.get('decoded_fps', 0) > 0
            and stats.get('incoming_fps', 0) > 0 and stats.get('codec') == codec
            and stats.get('size') == '1920x1080' and stats.get('target_fps') == 60
            and stats['stereo_decoder'] and stats['dummy_sink'])


def stream(args):
    params = ['stream', SERVER, args.app, '--display-mode', 'windowed', '--1080',
              '--fps', '60', '--bitrate', '25000', '--video-codec', args.codec,
              '--no-hdr', '--audio-config', 'stereo', '--audio-on-host',
              '--no-quit-after', '--no-game-optimization', '--no-absolute-mouse',
              '--capture-system-keys', 'never', '--no-background-gamepad',
              '--no-multi-controller']
    path = WORK / time.strftime('check-%Y%m%d-%H%M%S.log')
    initial = xinput_slots()
    observed = set()
    with path.open('xb') as log:
        proc = launch(params, log)
        try:
            print(json.dumps({'log': path.name, 'client_pid': proc.pid}), flush=True)
            deadline = time.monotonic() + args.seconds
            while time.monotonic() < deadline and proc.poll() is None:
                observed.update(xinput_slots() - initial)
                time.sleep(0.5)
        finally:
            close_client(proc)
    result = collect_stats(path.read_text('utf-8', errors='replace'))
    result['new_xinput_slots'] = sorted(observed)
    result['exit_code'] = proc.returncode
    print(json.dumps(result), flush=True)
    if proc.returncode or not valid_stream(result, args.codec):
        raise RuntimeError(f'Incomplete loopback verification. Check {path.name}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('prepare', 'list', 'pair', 'stream'))
    parser.add_argument('--app', default='GTA6')
    parser.add_argument('--codec', choices=('HEVC', 'H.264'), default='HEVC')
    parser.add_argument('--seconds', type=int, default=20)
    args = parser.parse_args()
    if args.action == 'prepare':
        prepare()
    verify(EXE, CLIENT_HASH)
    if not (CLIENT / 'portable.dat').is_file():
        raise RuntimeError('Missing portable.dat, refusing to use system profile')
    if args.action == 'prepare':
        print('Moonlight Qt 6.2.0 portable OK')
        return
    if args.action == 'pair':
        pair()
    if args.app not in list_apps():
        raise RuntimeError('Expected application not listed')
    if args.action == 'stream':
        if not 6 <= args.seconds <= 300:
            parser.error('--seconds must be in 6..300')
        stream(args)


if __name__ == '__main__':
    try:
        main()
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        print('Test failed:', 'timeout' if isinstance(error, subprocess.TimeoutExpired)
              else error, file=sys.stderr)
        sys.exit(1)
