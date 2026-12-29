"""Offline host unit tests or --board for isolated GPU startup plus a real touch round trip."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
import argparse, os, runpy, subprocess, sys, tempfile, threading, time, unittest

HERE=Path(__file__).resolve().parent
APPS=Path('/x08/apps')
app=runpy.run_path(str(HERE/'apple-music'))


def fake(run,flags,site,official):
    return ['/usr/bin/bwrap','--die-with-parent','--','chrome',*flags,site]


class Launch(unittest.TestCase):
    def test_direct(self):
        with tempfile.TemporaryDirectory() as d:
            for site in [app['URL'],app['URL']+'us/search']:
                def landed(poll):return site
                landed.resolved=lambda:True
                for official in (False,True):
                    cmd=app['startup_command']({'command':fake},Path(d),[],official,landed,None,None)
                    self.assertEqual(cmd,fake(d,[],site,official))
                    self.assertFalse(list(Path(d).iterdir()))

    def test_pending(self):
        for result,expected in [('gb/search','gb/search'),('',''),('cn/search?bad=1',''),
                                ('bad" onload="bad',''),('https://invalid','')]:
            event=threading.Event()
            def lookup(poll):
                if not event.wait(1):raise AssertionError('browser did not start in parallel')
                return app['URL']+result
            lookup.resolved=lambda:False
            with tempfile.TemporaryDirectory() as d:
                path=Path(d)/'storefront'
                with ThreadPoolExecutor(max_workers=2) as pool:
                    cmd=app['startup_command']({'command':fake},Path(d),['--kiosk'],True,lookup,None,pool)
                    self.assertEqual(cmd[2:5],['--ro-bind',str(path),'/run/music/storefront'])
                    self.assertEqual(cmd[-1],'file:///run/music/storefront/index.html')
                    self.assertIn('url=ready.html',(path/'index.html').read_text())
                    self.assertIn('url=https://music.apple.com/"',(path/'ready.html').read_text())
                    event.set()
                self.assertEqual(len(list(path.iterdir())),2)
                for f in path.iterdir():
                    page=f.read_text()
                    self.assertIn('url='+app['URL']+expected+'"',page)
                    self.assertNotIn('<script',page)
                    self.assertNotIn('bad',page)
                    self.assertEqual(f.stat().st_mode & 0o777,0o600)

    def test_deadline(self):
        import unittest.mock as mock
        gate=threading.Event()
        prepare=app['prepare_landing']
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(prepare.__globals__,
                prefers_home=lambda:False,local_landing=lambda:gate.wait(3)),ThreadPoolExecutor(2) as pool:
            start=time.monotonic()
            try:
                landing=prepare()
                cmd=app['startup_command']({'command':fake},Path(d),[],True,landing,None,pool)
                self.assertEqual(cmd[-1],'file:///run/music/storefront/index.html')
                pool.shutdown()
                self.assertIn('url=https://music.apple.com/"',(Path(d)/'storefront/index.html').read_text())
                self.assertLess(time.monotonic()-start,2)
            finally:gate.set()

    def test_fallback(self):
        def lookup(poll):return app['URL']+'cn/search'
        lookup.resolved=lambda:False
        with tempfile.TemporaryDirectory() as d:
            Path(d,'storefront').mkdir()
            cmd=app['startup_command']({'command':fake},Path(d),[],True,lookup,None,None)
            self.assertEqual(cmd,fake(d,[],lookup(None),True))


def board(version,delay):
    from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
    import pwd
    assert __debug__ and os.getuid()==0
    runtime=runpy.run_path(str(APPS/'apple_runtime.py'))
    user=pwd.getpwnam('music')
    assert user.pw_uid and user.pw_gid
    os.unshare(os.CLONE_NEWNET)
    assert not ({r.split(':')[0].strip() for r in Path('/proc/net/dev').read_text().splitlines()[2:]}-{'lo'})
    subprocess.run(['ip','link','set','lo','up'],check=True)
    os.setgroups([])
    os.setgid(user.pw_gid)
    os.setuid(user.pw_uid)
    os.umask(0o077)
    os.chdir('/tmp')
    os.environ.clear()
    os.environ.update(PATH='/usr/bin:/bin',USER='music',LOGNAME='music',LANG='C.UTF-8')
    assert runtime['ready']() and runtime['graphics_ready']()
    assert not Path('/tmp/.X11-unix/X99').exists()
    path=(APPS if version=='r5' else HERE)/'apple-music'
    source=path.read_text().replace("':8'","':99'").replace("X8'","X99'").replace("add :8 .","add :99 .")
    scope=dict(__file__=str(APPS/'apple-music'),__name__='isolated')
    exec(compile(source,str(path),'exec'),scope)
    pulse=scope['pulse_command']
    scope['pulse_command']=lambda run,virtual:pulse(run,virtual=True)
    scope['SOUND']=(Path('/dev/null'),)
    targets=[]
    points={}
    def mark(name):points.setdefault(name,round((time.monotonic()-start)*1000,1))
    class Page(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_GET(self):
            if self.path not in ('/','/cn/search'):return self.send_error(404)
            targets.append('search' if self.path=='/cn/search' else 'fallback')
            mark('target')
            data=b"""<!doctype html><style>body{margin:0;background:#800080;height:100vh}</style>
            <body onclick="document.body.style.background='#00ff00'"></body>"""
            self.send_response(200)
            self.send_header('Content-Type','text/html')
            self.send_header('Content-Length',str(len(data)))
            self.end_headers()
            self.wfile.write(data)
    http=ThreadingHTTPServer(('127.0.0.1',0),Page)
    threading.Thread(target=http.serve_forever,daemon=True).start()
    scope['URL']=f'http://127.0.0.1:{http.server_port}/'
    def lookup():
        time.sleep(delay/1000)
        mark('lookup')
        return scope['URL']+'cn/search'
    scope['local_landing']=lookup
    scope['prefers_home']=lambda:False
    def command(run,flags,site,official):
        assert official and '--use-angle=gles-egl' in flags and site.startswith(scope['URL'])
        flags=flags+['--disable-sync','--disable-component-update','--disable-background-networking','--mute-audio']
        return runtime['command'](run,flags,site,True,home=run/'private')
    scope['runpy']=SimpleNamespace(run_path=lambda p:dict(runtime,command=command))
    def tap(x,y):
        ev=[(3,0,y),(3,1,1279-x),(1,330,1),(0,0,0),(1,330,0),(0,0,0)]
        os.write(writer,b''.join(scope['EVENT'].pack(0,0,*e) for e in ev))
    launch=scope['start_browser']
    def begin(display,run,cmd,*args,**kw):
        mark('launch')
        points['parallel']=cmd[-1].startswith('file:')
        return launch(display,run,cmd,*args,**kw)
    scope['start_browser']=begin
    present=scope['Scanout'].present
    def scan(view,*args,**kwargs):
        n=present(view,*args,**kwargs)
        pos=((1279-640)*800+400)*4
        pixel=view.web[pos:pos+4]
        if pixel==bytes.fromhex('800080ff') and 'purple' not in points:
            mark('purple')
            tap(640,400)
        if pixel==bytes.fromhex('00ff00ff') and 'green' not in points:
            mark('green')
            tap(67,32)
        return n
    scope['Scanout'].present=scan
    reader,writer=os.pipe()
    with tempfile.TemporaryDirectory(dir='/tmp',prefix='open-') as td, os.fdopen(writer,'wb',0), \
            os.fdopen(reader,'rb',0) as touch,os.fdopen(os.memfd_create('panel'),'w+b',0) as fb:
        os.environ['HOME']=td
        fb.truncate(4096000)
        rear=bytearray(4096000)
        timeout=threading.Timer(20,tap,(67,32))
        start=time.monotonic()
        timeout.start()
        try:rc=scope['kiosk'](fb,touch,Path(td),3,rear,object())
        finally:timeout.cancel()
    print(version,'probe_ms',delay,'target',targets,'ms',points,'rc',rc,flush=True)
    assert rc==0 and len(targets)==1 and points['green']>points['purple']>=points['target']
    assert not Path('/tmp/.X11-unix/X99').exists()


if __name__=='__main__':
    if '--board' not in sys.argv:unittest.main()
    parser=argparse.ArgumentParser()
    parser.add_argument('--board',choices=['r5','next'],required=True)
    parser.add_argument('--delay',type=int,default=1250)
    args=parser.parse_args()
    board(args.board,args.delay)
