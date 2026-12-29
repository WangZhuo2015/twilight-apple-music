"""X08C-only. Real packaged kiosk, temporary profile, null sink and offline color page.

Exercise the touch toolbar, keyboard and browser hand-off over the production
SOCK_SEQPACKET channel. No physical input, LCD, account, web or media access.
"""
import contextlib
import json
import mmap
import os
from pathlib import Path
import pwd
import runpy
import socket
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace

ROOT=Path('/x08/twilight')
KIOSK=ROOT/'bin/apple-music'
SOCKET=Path('/tmp/.X11-unix/X8')
SIZE=1280*800*4


def require(value,why):
    if not value:
        raise RuntimeError(why)


def isolate():
    user=pwd.getpwnam('music')
    require(not os.getuid() and user.pw_uid and user.pw_gid,'music account')
    require(not SOCKET.exists() and not Path('/tmp/.X8-lock').exists(),'occupied display')
    os.unshare(os.CLONE_NEWNET)
    subprocess.run(['ip','link','set','lo','up'],check=True)
    os.setgroups([])
    os.setgid(user.pw_gid)
    os.setuid(user.pw_uid)
    os.chdir('/tmp')
    os.umask(0o077)
    os.environ.clear()
    os.environ.update(PATH='/usr/bin:/bin',LANG='C.UTF-8',USER='music',LOGNAME='music')


def run(stack,run,external=None,cancel=False,feedback=None,visits=1):
    os.environ['HOME']=str(run)
    app=runpy.run_path(str(KIOSK))['kiosk'].__globals__
    require(app['BOARD']==Path('/x08/apps') and app['HERE']==KIOSK.parent,'kiosk directories')
    require(Path(app['player_module']().__file__)==KIOSK.with_name('apple_player.py'),'player version')
    rt=runpy.run_path(str(app['BOARD']/'apple_runtime.py'))
    require(rt['ready']() and rt['graphics_ready'](),'GPU preflight')
    def command(folder,flags,site,official):
        require(official and '--use-angle=gles-egl' in flags,'hardware browser')
        flags=flags+['--mute-audio','--disable-sync','--disable-component-update','--disable-background-networking']
        return rt['command'](folder,flags,'data:text/html,<body bgcolor=purple>',True,rt['ROOT'],run/'profile')
    def load(path):
        require(Path(path)==app['BOARD']/'apple_runtime.py','runtime')
        return dict(rt,command=command)
    pulse=app['pulse_command']
    app.update(runpy=SimpleNamespace(run_path=load),SOUND=(Path('/dev/null'),),HOME=run,
               pulse_command=lambda folder,virtual:pulse(folder,virtual=True),
               prepare_landing=lambda page:lambda poll:app['URL'])
    fb=stack.enter_context(os.fdopen(os.memfd_create('screen'),'w+b',0))
    fb.truncate(SIZE)
    front=stack.enter_context(mmap.mmap(fb.fileno(),SIZE,access=mmap.ACCESS_READ))
    rear=bytearray(SIZE)
    reader,writer=os.pipe()
    stack.callback(os.close,writer)
    touch=stack.enter_context(os.fdopen(reader,'rb',0))
    if external is None:
        channel,peer=socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
        stack.callback(channel.close)
        channel.settimeout(20)
    else:
        peer=external
    stack.callback(peer.close)
    mode=3
    seat=app['TwilightSeat'](peer,'home' if external is not None else 'search')
    start=time.monotonic()
    results=[]

    def wait(predicate,reason):
        deadline=time.monotonic()+6
        while not predicate():
            require(time.monotonic()<deadline,reason)
            time.sleep(.02)

    def tap(x,y):
        # Inverse of calibration mode 3, injected into this test's pipe only.
        events=[(3,0,y),(3,1,1279-x),(1,330,1),(0,0,0),(1,330,0),(0,0,0)]
        os.write(writer,b''.join(app['EVENT'].pack(0,0,*e) for e in events))

    def drive():
        try:
            require(channel.recv(8192)==b'ready','no first surface')
            require(not any(front[:1024]) and not any(rear[:1024]),'painted before transfer')
            tap(60,31)
            channel.sendall(b'paint')
            require(channel.recv(8192)==b'front','missing front')
            middle=((1279-640)*800+400)*4
            wait(lambda:rear[middle:middle+4]==bytes.fromhex('800080ff'),'missing visible page')
            print('first_paint_ms',round(1000*(time.monotonic()-start)))
            at=((1279-700)*800+552)*4+3
            wait(lambda:front[at]==0,'covered')
            tap(1230,31)
            wait(lambda:front[at]==255,'keyboard')
            tap(1230,31)
            wait(lambda:front[at]==0,'keyboard dismissal')
            tap(239,32)
            packet=channel.recv(8192)
            require(packet[:1]==b'B' and json.loads(packet[1:])[2]=='Stopped','background')
            stamp=time.monotonic()
            channel.sendall(b'fresume')
            require(channel.recv(8192)==b'front','resume')
            print('resume_ack_ms',round(1000*(time.monotonic()-stamp)))
            tap(60,31)
            results.append('ok')
        except Exception as exc:
            results.append(str(exc) if type(exc)==RuntimeError else type(exc).__name__)
            with contextlib.suppress(OSError):
                channel.shutdown(socket.SHUT_RDWR)

    middle=((1279-640)*800+400)*4
    if feedback is not None:
        # The foreground normally overwrites both planes while Chrome is in
        # the background. Do the same to the sentinel in this private buffer.
        # An old frame or just a "front" acknowledgement must not pass.
        background=seat.background
        def release(*args,**kwargs):
            rear[middle:middle+4]=bytes(4)
            return background(*args,**kwargs)
        seat.background=release

    def return_to_player():
        for _ in range(visits):
            while not finished.wait(.008):
                if rear[middle:middle+4]!=bytes.fromhex('800080ff'):
                    continue
                if feedback is not None:
                    os.write(feedback,time.monotonic_ns().to_bytes(8,'big'))
                time.sleep(.4)
                tap(239,32)
                results.append('ok')
                break
            else:
                return
            if feedback is not None:
                while any(rear[middle:middle+4]):
                    if finished.wait(.01):
                        return

    finished=threading.Event()
    driver=threading.Thread(target=drive if external is None else return_to_player,daemon=True)
    driver.start()
    try:
        rc=app['kiosk'](fb,touch,run,mode,rear,seat)
    finally:
        finished.set()
        peer.close()
    driver.join(2)
    require(rc==0 and results==([] if cancel else ['ok']*visits) and not SOCKET.exists(),f'seat {rc} {results}')
    if external is None:
        print('PASS offline accelerated kiosk, keyboard, background, resume, exit')


if __name__=='__main__':
    isolate()
    with contextlib.ExitStack() as stack:
        folder=stack.enter_context(tempfile.TemporaryDirectory(prefix='music-check-',dir='/tmp'))
        run(stack,Path(folder))
