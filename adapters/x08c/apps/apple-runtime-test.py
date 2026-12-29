"""Offline check of Chrome's real X11 path. No account, content, license server, or speakers."""
import contextlib,json,os,pwd,runpy,signal,subprocess,sys,tempfile,time
from pathlib import Path
BASE=Path(__file__).resolve().parent
app=runpy.run_path(str(BASE/'apple-music'))
runtime=runpy.run_path(str(BASE/'apple_runtime.py'))
PAGE="""<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; media-src 'none'">
<title>Starting</title><button style="width:100vw;height:100vh">Start</button>
<script>
(async()=>{
 const mark={};
 try{
  const mime='audio/mp4; codecs="mp4a.40.2"';
  mark.aacMSE=MediaSource.isTypeSupported(mime);
  for(const scheme of ['auto','cenc','cbcs']){
   try{
    mark[scheme]='request'; const access=await navigator.requestMediaKeySystemAccess('com.widevine.alpha',[{
      initDataTypes:['cenc'],sessionTypes:['temporary'],persistentState:'not-allowed',
      distinctiveIdentifier:'not-allowed',audioCapabilities:[scheme=='auto'?{contentType:mime}:{contentType:mime,encryptionScheme:scheme}]
    }]);
    mark[scheme]='create'; const keys=await access.createMediaKeys();
    const audio=document.createElement('audio');
    mark[scheme]='attach'; await audio.setMediaKeys(keys);
    mark[scheme]=!!audio.mediaKeys;
    await audio.setMediaKeys(null);
   }catch(e){mark[scheme]+='-'+e.name;}
  }
  document.querySelector('button').onclick=async()=>{
    document.querySelector('button').style.background='#195c91';
    // Submit the button frame before opening the virtual audio sink.
    // Creating an AudioContext can block the main thread on this board.
    await new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)));
    const ctx=new AudioContext();
    window.ctx=ctx;
    const silence=ctx.createBufferSource();
    silence.buffer=ctx.createBuffer(1,48000,48000);silence.loop=true;
    silence.connect(ctx.destination);silence.start();await ctx.resume();
    mark.sound=ctx.state;
    mark.rate=ctx.sampleRate;
    document.title='X08OK'+JSON.stringify(mark);
  };
  document.title='X08TAP'+JSON.stringify(mark);
 }catch(e){document.title='X08ERR'+e.name;}
})();
</script>"""
def isolate():
    u=pwd.getpwnam('music')
    assert u.pw_gid and u.pw_uid and not os.getuid()
    os.unshare(os.CLONE_NEWNET)
    assert not ({r.split(':')[0].strip() for r in Path('/proc/net/dev').read_text().splitlines()[2:]}-{'lo'})
    subprocess.run(['ip','link','set','lo','up'],check=True)
    os.setgroups([])
    os.setgid(u.pw_gid)
    os.setuid(u.pw_uid)
    os.umask(0o077)
    os.chdir('/tmp')
    os.environ.clear()
    os.environ.update(PATH='/usr/bin:/bin',USER='music',LOGNAME='music',LANG='C.UTF-8')

def test(root,run,exercise=None,page=PAGE,*,gpu=False):
    if gpu and not runtime['graphics_ready']():
        raise RuntimeError('Chrome GPU acceptance missing for this boot')
    from Xlib import X
    from Xlib.display import Display
    from Xlib.ext.xtest import fake_input
    home=run/'home'
    home.mkdir()
    from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
    import threading
    class Local(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_GET(self):
            if self.path!='/':return self.send_error(404)
            self.send_response(200)
            self.send_header('Content-Type','text/html; charset=utf-8')
            self.end_headers()
            self.wfile.write(page.encode())
    server=ThreadingHTTPServer(('127.0.0.1',0),Local)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    children=[]
    watch=None
    def launch(*args):
        p=subprocess.Popen(args,start_new_session=True,stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        children.append(p)
        return p
    def check():
        for p in children:
            if p.poll() is not None:raise RuntimeError(Path(p.args[0]).name+' exited '+str(p.returncode))
    auth=run/'auth'
    auth.touch()
    sock=Path('/tmp/.X11-unix/X99')
    assert not sock.exists()
    os.environ.update(HOME=str(run),DISPLAY=':99',XAUTHORITY=str(auth),XDG_RUNTIME_DIR=str(run),
                      PULSE_SERVER='unix:'+str(run/'audio'))
    subprocess.run(['xauth','-q','source','-'],check=True,text=True,input='add :99 . '+os.urandom(16).hex()+'\n')
    try:
        launch('Xvfb',':99','-nolisten','tcp','-noreset','-auth',str(auth),'-screen','0','1280x736x24','-fbdir',str(run),'-nocursor','-extension','MIT-SHM')
        launch(*app['pulse_command'](run,virtual=True))
        for _ in range(100):
            check()
            if sock.exists() and (run/'audio').exists():break
            time.sleep(.08)
        assert app['select_speaker']()
        display=Display(':99')
        screen=display.screen().root
        launch(*app['wm_command'](run))
        app['wait_for_wm'](display,children[-1])
        start=time.monotonic()
        flags=app['browser_flags'](gpu)+['--disable-sync','--disable-component-update','--disable-background-networking']
        bus=app['media_bus'](run,launch)
        services=len(children)
        command=runtime['command'](run,flags,'http://127.0.0.1:%s/'%server.server_port,True,root,home)
        read_fd,write_fd=os.pipe()
        def launch_checked(*args):
            if len(children)>services:children.pop()
            return launch(*args)
        try:
            with os.fdopen(read_fd,'rb',0) as touch:
                state=app['start_browser'](display,launch_checked,command,touch,0,lambda _:print('retry-window',flush=True))
                if state!='open':raise RuntimeError('no visible browser')
        finally:os.close(write_fd)
        browser=children[-1]
        if exercise:
            exercise(app,display,run,children,bus)
            app['close_browser'](display,browser)
            assert browser.poll()==0
            print('PASS window_exit 0')
            return
        windows=display.intern_atom('_NET_CLIENT_LIST')
        label=display.intern_atom('_NET_WM_NAME')
        sent=reported=False
        while time.monotonic()-start<45:
            check()
            time.sleep(.18)
            prop=screen.get_full_property(windows,X.AnyPropertyType)
            if not prop:continue
            for wid in prop.value:
                win=display.create_resource_object('window',int(wid))
                try:title=win.get_full_property(label,X.AnyPropertyType)
                except Exception:continue
                if title is None:continue
                s=title.value.decode(errors='replace')
                if 'X08ERR' in s:raise ValueError('page error')
                if 'X08TAP' in s and (not sent or time.monotonic()-sent>3):
                    print('window_ms',round((time.monotonic()-start)*1000),'media',s[s.find('{'):s.find('}')+1],flush=True)
                    time.sleep(1.3)
                    if watch is None:
                        watch=app['DamageWatch']()
                        assert watch.client is not None
                    assert watch.due(time.monotonic(),True)
                    fake_input(display,X.MotionNotify,x=500,y=350)
                    fake_input(display,X.ButtonPress,1)
                    fake_input(display,X.ButtonRelease,1)
                    display.flush()
                    sent=time.monotonic()
                    # Observe XDamage immediately. Audio activation and pactl may
                    # finish after this notification's two-second recovery timer.
                    from PIL import Image
                    with app['open_frame'](run) as frame:
                        panel=bytearray(4096000)
                        bar=Image.new('RGB',(1280,64))
                        view=app['Scanout'](panel,frame,[bar])
                        offset=((1279-300)*800+264)*4
                        deadline=watch.check_at
                        while time.monotonic()<deadline:
                            if watch.due(time.monotonic()):
                                view.refresh(bar,0)
                                if panel[offset:offset+4]==bytes.fromhex('195c91ff'):
                                    print('PASS Chrome damage to rotated pixel',flush=True)
                                    break
                            time.sleep(.05)
                        else:raise TimeoutError('missed browser repaint')
                if 'X08OK' in s:
                    result=json.loads(s[s.find('{'):s.find('}')+1])
                    inputs=json.loads(subprocess.check_output(['pactl','--format=json','list','sink-inputs'],timeout=4))
                    result['pulse']=any(p.get('client') is not None and not p.get('corked') for p in inputs)
                    if not result['pulse']:
                        if not reported:print("No pulse",result,len(inputs));reported=True
                        continue
                    result['keys']=result['cenc'] is True and result['cbcs'] is True
                    result['package'],result['sha256']=(root/'version').read_text().splitlines()
                    print(json.dumps(result,sort_keys=True),flush=True)
                    if result['aacMSE'] and result['keys'] and result['sound']=='running':
                        app['close_browser'](display,children[-1])
                        print('window_exit',children[-1].poll())
                        return
                    raise ValueError('incomplete media support')
        raise TimeoutError('no offline report')
    finally:
        if watch:watch.close()
        server.shutdown();server.server_close()
        for child in reversed(children):
            if child.poll() is None:
                with contextlib.suppress(ProcessLookupError):os.killpg(child.pid,signal.SIGTERM)
                try:child.wait(4)
                except subprocess.TimeoutExpired:child.kill();child.wait()

if __name__=='__main__':
    root=Path(sys.argv[1]).resolve()
    isolate()
    with tempfile.TemporaryDirectory(dir='/tmp',prefix='x08-offline-') as td:
        test(root,Path(td),gpu='--gpu' in sys.argv[2:])
