#!/usr/bin/python3 -IBu
"""Maintenance only. Send one second of digital silence using the real playback seat."""
import concurrent.futures
import fcntl
import json
import os
from pathlib import Path
import runpy
import subprocess as sp
import time

app = runpy.run_path(str(Path(__file__).resolve().with_name('apple-music')))


def route():
    return sp.check_output(['/x08/apps/pcm-route', '--check'], timeout=2).splitlines()[0]


def silent(fb, touch, run, mode, rear=None):
    os.environ.update(PULSE_SERVER='unix:' + str(run / 'audio'),
                      XDG_RUNTIME_DIR=str(run), HOME=str(run))
    try:
        assert os.getuid() and os.getgid()
        with sp.Popen(app['pulse_command'](run, virtual=False), stdin=sp.DEVNULL,
                      stdout=sp.DEVNULL, stderr=sp.DEVNULL) as pulse:
            try:
                for _ in range(100):
                    if (run / 'audio').exists() or pulse.poll() is not None:
                        break
                    time.sleep(.03)
                assert pulse.poll() is None and app['select_speaker']()
                nodes = {p.readlink() for p in Path(f'/proc/{pulse.pid}/fd').iterdir()
                         if p.is_symlink()}
                assert app['SOUND'][0] in nodes
                print('x08_mono ->', app['SOUND'][0], 'music uid', os.getuid())
                def owns_device():
                    return any(p.readlink()==app['SOUND'][0] for p in Path(f'/proc/{pulse.pid}/fd').iterdir()
                               if p.is_symlink())
                assert app['suspend_audio'](True)
                assert not owns_device()
                print('PASS private sink released the real ALSA device',flush=True)
                assert app['suspend_audio'](False)
                assert owns_device()
                print('PASS private sink reclaimed the real ALSA device',flush=True)
                with sp.Popen(['pacat', '--raw', '--playback', '--format=s16le',
                               '--channels=2', '--rate=48000', '--latency-msec=60'],
                              stdin=sp.PIPE) as stream, concurrent.futures.ThreadPoolExecutor(1) as pool:
                    try:
                        written = pool.submit(stream.communicate, bytes(48000 * 4), timeout=5)
                        time.sleep(.45)
                        inputs = json.loads(sp.check_output(
                            ['pactl', '--format=json', 'list', 'sink-inputs'], timeout=2))
                        assert len(inputs) == 2 and len({s['sink'] for s in inputs}) == 2
                        assert not any(s['corked'] for s in inputs)
                        active = route()
                        print('during', active.decode())
                        assert active == b'X08C PA Active = 1'
                        written.result()
                        assert stream.returncode == 0
                    finally:
                        if stream.poll() is None:
                            stream.kill()
            finally:
                pulse.terminate()
                try:
                    pulse.wait(timeout=2)
                except sp.TimeoutExpired:
                    pulse.kill()
        return 0
    except Exception:
        import traceback
        traceback.print_exc()
        return 15


def permissions():
    return [(s.st_uid, s.st_gid, s.st_mode) for s in (p.stat() for p in app['SOUND'])]


if __name__ == '__main__':
    if not __debug__ or os.getuid() != 0:
        raise SystemExit(2)
    os.unshare(os.CLONE_NEWNET)
    with open('/run/x08-display', 'r+b') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        before = permissions()
        idle = route()
        print('before', idle.decode(), flush=True)
        assert idle == b'X08C PA Active = 0'
        app['run'].__globals__['kiosk'] = silent
        app['run'].__globals__['rear_plane'] = lambda stack: None
        try:
            assert app['run']() == 0
        finally:
            assert permissions() == before
            for _ in range(80):
                if route() == idle:
                    break
                time.sleep(.1)
            assert route() == idle
            print('after', idle.decode(), 'device permissions restored')
        print('PASS real PCM 48000 frames of silence')
