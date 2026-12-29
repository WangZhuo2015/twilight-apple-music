"""Exercise the packaged Tauri hand-off to the real offline Chrome fixture on X08C."""
import contextlib
import os
from pathlib import Path
import select
import socket
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

HERE=Path(__file__).resolve()
VISITS=4
sys.path.insert(0,str(HERE.parent))
import kiosk_local as fixture
from kiosk_local import require


def worker(fd,cancel,feedback):
    # Drop privileges and use the private profile and virtual speaker every time.
    fixture.isolate()
    with contextlib.ExitStack() as stack:
        folder=stack.enter_context(tempfile.TemporaryDirectory(prefix='music-check-',dir='/tmp'))
        stack.callback(os.close,feedback)
        fixture.run(stack,Path(folder),socket.socket(fileno=fd),cancel,feedback,VISITS)


def integration(stack):
    sys.path[:0]=['/x08/twilight/service','/x08/apps']
    import music,panel,supervisor,window
    from Xlib import X
    from Xlib.display import Display
    from Xlib.ext.xtest import fake_input

    def available():
        return int(Path('/proc/meminfo').read_text().split('MemAvailable:')[1].split()[0])//1024
    minimum=[available()]
    require(minimum[0]>485,'memory')
    # The test must never delegate to the normal account or lock the live display.
    children=[]
    reader,writer=os.pipe()
    stack.callback(os.close,reader)
    stack.callback(os.close,writer)
    def spawn(page):
        require(page=='home' and len(children)<2,'unexpected dispatch')
        parent,child=socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
        with child:
            proc=subprocess.Popen([sys.executable,'-IBu',str(HERE),'--worker',str(child.fileno()),
                                   'cancel' if not children else 'show',str(writer)],pass_fds=(child.fileno(),writer),
                                  stdin=subprocess.DEVNULL)
        children.append(proc)
        return parent,proc

    class Client(supervisor.Backend):
        def __init__(self,channel):
            super().__init__(channel,page='music')
            self.calls=[]
            self.ended=[]
            self.handoffs=0
        def poll(self):
            return
        def emit(self,event,value):
            if event=='shell.cover' and value.get('covered'):
                self.handoffs+=1
            super().emit(event,value)
        def dispatch(self,op,args):
            if op=='music.collection':
                # Never launch the real account or contact Apple. The
                # independent media test covers the real native command.
                require(args in ({'kind':'songs','offset':0},{'kind':'charts','offset':0}),
                        'unexpected collection request')
                self.calls.append(op)
                return dict(code='login',signed=False,region='us')
            if op=='music.browse':
                require(args=={'page':'home'},'only user login opens a foreground seat')
            require(op in ('shell.page','shell.ready','shell.present','music.browse','music.cancel',
                           'music.status','ime.close'),'restricted')
            if op=='shell.page':
                require(args.get('page')=='music','route')
            self.calls.append(op)
            state=super().dispatch(op,args)
            if op=='music.browse':
                self.ended.append(state['active'])
            return state

    display=Path(stack.enter_context(tempfile.TemporaryDirectory(dir='/tmp')))/'display'
    stack.enter_context(patch.multiple(music,DISPLAY=display,_spawn=spawn))
    runtime=window.Runtime(stack)
    host=Client(runtime.channel)
    stack.callback(host.close)
    screen=panel.Display(stack,runtime,host,headless=True)
    host.start()
    failed=[]

    def test():
        def wait(fn,reason,limit=18):
            until=time.monotonic()+limit
            while not fn():
                minimum[0]=min(minimum[0],available())
                require(minimum[0]>94 and time.monotonic()<until and not host.failure.is_set(),reason)
                time.sleep(.045)

        def tap(x,y):
            fake_input(client,X.MotionNotify,x=x,y=y)
            fake_input(client,X.ButtonPress,1)
            client.flush()
            time.sleep(.08)
            fake_input(client,X.ButtonRelease,1)
            client.flush()

        def login():
            tap(1027,58)
            time.sleep(.55)
            tap(876,499)

        def painted(since):
            require(select.select([reader],[],[],5)[0],'no new browser pixels')
            timestamp=int.from_bytes(os.read(reader,8),'big')/1e9
            require(since<=timestamp<=time.monotonic(),'old browser pixels')
            return round((timestamp-since)*1000)

        try:
            wait(host.visible.is_set,'initial render')
            with patch.dict(os.environ,XAUTHORITY=str(runtime.auth)):
                client=Display(runtime.display)
            stack.callback(client.close)
            time.sleep(.75)
            require(not children and host.calls.count('music.collection')==2,
                    'no login on startup or subscription failure')
            login()
            wait(lambda:len(children)==1,'staged browser')
            mark=screen.frames
            wait(lambda:screen.frames>=mark+2,'Tauri still responsive',3)
            require(host.handoffs==0,'early focus transfer')
            then=time.monotonic()
            tap(893,498)
            wait(lambda:'music.cancel' in host.calls,'cancel click',2)
            wait(lambda:host.ended==[False],'cancel exit')
            require(host.handoffs==0 and children[0].poll()==0,'cancel reached screen')
            print('cancel_ms',round((time.monotonic()-then)*1000),'no screen transfer')
            time.sleep(.85)
            mark=screen.frames
            then=time.monotonic()
            login()
            wait(lambda:len(children)==2,'retry')
            wait(host.handoff.is_set,'ready frame',25)
            print('Tauri updates before focus',screen.frames-mark,'ready_ms',round((time.monotonic()-then)*1000),
                  'paint_ms',painted(then))
            wait(lambda:host.ended==[False,True] and not host.handoff.is_set(),'return')
            require(host.handoffs==1 and children[1].poll() is None,'single foreground grant')
            wait(lambda:host.music.call('music.status',{})['active'],'player connection')
            for visit in range(2,VISITS+1):
                time.sleep(.75)
                then=time.monotonic()
                login()
                wait(lambda:host.handoffs==visit and host.handoff.is_set(),'resume')
                print('return',visit-1,'paint_ms',painted(then))
                wait(lambda:host.ended==[False]+[True]*visit and not host.handoff.is_set(),'return to panel')
                require(len(children)==2 and children[1].poll() is None,'restarted browser')
            host.music.call('music.control',dict(action='stop'))
            require(children[1].poll()==0,'cleanup')
            print('PASS Tauri browser cancel, launch, return and stop. Minimum available MiB',minimum[0])
        except Exception as exc:
            print('failed',type(exc).__name__,str(exc) if type(exc)==RuntimeError else '',
                  host.calls[-8:],host.ended,host.handoffs,'MiB',minimum[0])
            failed.append(True)
        finally:
            host.exit()

    driver=threading.Thread(target=test,daemon=True)
    driver.start()
    screen.run()
    driver.join(3)
    require(not failed and not driver.is_alive(),'seat integration')


if __name__=='__main__':
    if sys.argv[1:2]==['--worker']:
        worker(int(sys.argv[2]),sys.argv[3]=='cancel',int(sys.argv[4]))
    else:
        os.umask(0o077)
        os.unshare(os.CLONE_NEWNET)
        with contextlib.ExitStack() as stack:
            integration(stack)
