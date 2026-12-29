"""Verify the actual ARM64 Tauri shelf on X08C with no network, speaker or account."""
import contextlib
import os
from pathlib import Path
import sys
import threading
import time
from unittest.mock import patch


def require(value, reason):
    if not value:
        raise RuntimeError(reason)


def available():
    return int(Path('/proc/meminfo').read_text().split('MemAvailable:')[1].split()[0]) // 1024


def exercise(stack, folder=None):
    sys.path[:0] = ['/x08/twilight/service', '/x08/apps']
    import panel, supervisor, window
    from Xlib import X
    from Xlib.display import Display
    from Xlib.ext.xtest import fake_input

    minimum = [available()]
    require(minimum[0] > 390, 'not enough free memory')
    requests, failed = [], []
    row = dict(type='songs', ref='a'*24, title='A', subtitle='B', duration=150, available=True)

    class Client(supervisor.Backend):
        def poll(self):
            return

        def dispatch(self, op, args):
            if op == 'music.collection':
                requests.append((time.monotonic(), args))
                state = dict(signed=True, region='us')
                if len(requests) in (1, 3):
                    return dict(state, code='subscription', subscriptionActive=False)
                if len(requests) in (2, 4):
                    return dict(state, code='ok', rows=[row], more=0)
                return dict(state, code='unavailable')
            if op not in ('shell.page', 'shell.ready', 'shell.present', 'music.status', 'ime.close') or (
                    op == 'shell.page' and args.get('page') != 'music'):
                failed.append('unexpected action')
                self.exit()
                raise RuntimeError('unexpected action')
            return super().dispatch(op, args)

    runtime = window.Runtime(stack, folder=folder)
    host = Client(runtime.channel, page='music')
    stack.callback(host.close)
    screen = panel.Display(stack, runtime, host, headless=True)
    host.start()

    def wait(fn, reason, limit=16):
        deadline = time.monotonic()+limit
        while not fn():
            minimum[0] = min(minimum[0], available())
            require(minimum[0] > 150 and time.monotonic() < deadline and
                    not host.exiting.is_set() and not host.failure.is_set(), reason)
            time.sleep(.08)

    def check():
        try:
            wait(lambda:host.visible.is_set() and len(requests) >= 2, 'launch')
            with patch.dict(os.environ, XAUTHORITY=str(runtime.auth)):
                client = Display(runtime.display)
            stack.callback(client.close)

            def tap(x, y):
                fake_input(client, X.MotionNotify, x=x, y=y)
                fake_input(client, X.ButtonPress, 1)
                client.flush()
                time.sleep(.08)
                fake_input(client, X.ButtonRelease, 1)
                client.flush()

            time.sleep(.65)
            library = dict(kind='songs', offset=0)
            require([r for _,r in requests] == [library,dict(kind='charts',offset=0)], 'landing')
            tap(148, 395)
            wait(lambda:len(requests) >= 3, 'open library', 4)
            require(requests[2][1] == library, 'request for library')
            wait(lambda:len(requests) >= 4, 'automatic recheck', 37)
            gap = requests[3][0] - requests[2][0]
            require(29.7 <= gap <= 37 and requests[3][1] == library, 'bounded retry')
            time.sleep(1.2)
            require(len(requests) == 4 and not host.handoff.is_set(), 'unexpected autoplay or login')
            tap(716, 141)
            wait(lambda:len(requests) >= 5, 'tap restored song', 4)
            require(requests[4][1] == dict(kind='play',ref=row['ref']), 'wrong song')
            print('PASS native library recovery, explicit selection, no browser or audio',
                  'retry seconds',round(gap,2),'minimum MiB',minimum[0],flush=True)
        except Exception as exc:
            failed.append(str(exc))
        finally:
            host.exit()

    worker = threading.Thread(target=check, daemon=True)
    worker.start()
    screen.run()
    worker.join(3)
    require(not worker.is_alive() and not failed, failed or 'thread did not stop')


if __name__ == '__main__':
    os.umask(0o077)
    os.unshare(os.CLONE_NEWNET)
    with contextlib.ExitStack() as stack:
        exercise(stack)
