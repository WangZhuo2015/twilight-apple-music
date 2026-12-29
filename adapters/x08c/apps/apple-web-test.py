"""Real isolated Chrome navigation and scroll path. No network, accounts or audio content."""
import contextlib,os,runpy,sys,tempfile,threading,time
from pathlib import Path

HERE=Path(__file__).resolve().parent
test=runpy.run_path(str(HERE/'apple-runtime-test.py'))
PAGE="""<!doctype html><meta charset=utf-8>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'">
<style>*{margin:0;padding:0}body{height:3500px}#row{width:100%;height:190px;overflow:auto}
#rail{height:170px;width:6000px;background:linear-gradient(90deg,#323232,red)}
button{height:160px;width:48vw}dialog{margin:auto;width:400px;height:260px}</style>
<div id="row"><div id="rail"></div></div><button id="go">Open</button><button id="pop">Dialog</button><dialog id="box"></dialog>
<input style="position:absolute;left:60px;top:470px;height:92px;width:750px" autocomplete="off">
<script>
const base=devicePixelRatio, rowEl=document.querySelector('#row'), modal=document.querySelector('dialog');
let clicks=0;
function mark(){
 document.title=['local',rowEl.scrollLeft>0?'moved':'origin',scrollY>0?'down':'top',
   location.hash?'second':'first',modal.open?'open':'closed',
   devicePixelRatio>base?'larger':devicePixelRatio<base?'smaller':'base',clicks,'end'].join('-');
}
document.querySelector('#go').onclick=()=>{history.pushState({},'','#details');mark()};
document.querySelector('#pop').onclick=()=>{modal.showModal();mark()};
document.querySelector('#rail').onclick=()=>{clicks++;mark()};
modal.onclose=onpopstate=onresize=onscroll=rowEl.onscroll=mark;
document.querySelector('input').oninput=e=>{
 const values=['q','qQ','qQW','qQW8'];
 document.title='local-dock'+values.indexOf(e.target.value)+'-0-end';
};
mark();
</script>"""


def exercise(app,display,run,children,bus):
    from PIL import ImageFont
    from Xlib import X
    from Xlib.display import Display
    font=ImageFont.truetype(app['FONT'],24)
    # Exercise the real preference writer only inside this test's empty home.
    app['remember_start'].__globals__['HOME']=run
    def expect_home(expected):
        limit=time.monotonic()+2
        while (run/'.start-home').exists()!=expected:
            if time.monotonic()>limit:raise AssertionError('start page preference')
            time.sleep(.02)
        print('PASS start page','home' if expected else 'search',flush=True)
    ui=app['overlays'](font)
    front,rear=bytearray(4096000),bytearray(4096000)
    reader,writer=os.pipe()
    def event(kind,code,value):
        os.write(writer,app['EVENT'].pack(0,0,kind,code,value))
    def contact(x,y,end=None):
        event(3,0,y)
        event(3,1,1279-x)
        event(1,330,1)
        event(0,0,0)
        if end:
            event(3,0,end[1])
            event(3,1,1279-end[0])
            event(0,0,0)
        event(1,330,0)
        event(0,0,0)
    errors=[]
    def inputs():
        x=Display()
        root=x.screen().root
        label=x.intern_atom('_NET_WM_NAME')
        clients=x.intern_atom('_NET_CLIENT_LIST')
        def wait(name,want,timeout=3):
            start=time.monotonic()
            last='not ready'
            while time.monotonic()-start<timeout:
                windows=root.get_full_property(clients,X.AnyPropertyType)
                for wid in windows.value if windows else []:
                    win=x.create_resource_object('window',int(wid))
                    title=win.get_full_property(label,X.AnyPropertyType)
                    if not title:continue
                    data=title.value.decode(errors='replace')
                    if 'local-' in data:last=data.split('local-',1)[1].split('-end')[0]
                    if 'local-'+want+'-0-end' in data:
                        print('PASS',name,'ms',round((time.monotonic()-start)*1000,1),flush=True)
                        time.sleep(.25)
                        return
                time.sleep(.02)
            print('FAIL',name,last,flush=True)
            errors.append(name)
        top='origin-top-first-closed-base'
        try:
            wait('ready',top,12)
            time.sleep(.4)
            contact(850,150,(712,152))
            wait('horizontal',top.replace('origin','moved'))
            contact(300,168,(800,176))
            wait('reverse',top)
            contact(251,332)
            wait('open',top.replace('first','second'))
            contact(1130,32)
            contact(205,32)
            wait('back',top)
            contact(320,32)
            wait('forward',top.replace('first','second'))
            contact(205,32)
            wait('back again',top)
            contact(872,330)
            wait('dialog',top.replace('closed','open'))
            contact(950,32)
            wait('escape',top)
            contact(718,32)
            wait('zoom in',top.replace('base','larger'))
            contact(580,32)
            wait('reset',top)
            contact(445,32)
            wait('zoom out',top.replace('base','smaller'))
            contact(580,32)
            wait('reset again',top)
            contact(432,667,(434,478))
            wait('vertical',top.replace('top','down'))
            contact(830,32)
            wait('home',top)
            contact(1031,32)
            contact(868,32)
            expect_home(True)
            contact(1130,32)
            contact(1031,32)
            contact(1126,32)
            time.sleep(.2)
            expect_home(True)
            contact(1130,32)
            contact(1031,32)
            contact(592,32)
            expect_home(False)
            wait('page retained',top)
            contact(1210,32)
            contact(857,650,(425,650))
            contact(1210,32)
            time.sleep(.65)
            wait('no accidental click or keyboard scroll',top)
            contact(172,571)
            contact(1210,32)
            contact(47,162)
            wait('automatic top keyboard','dock0')
            contact(60,355)
            contact(47,162)
            wait('shift','dock1')
            contact(1115,355)
            contact(149,573)
            wait('move down and keep shift','dock2')
            contact(60,755)
            contact(1115,755)
            contact(789,98)
            wait('move up and type','dock3')
            contact(1220,356)
        except BaseException as e:errors.append(e)
        finally:
            contact(65,30)
            x.close()
    thread=threading.Thread(target=inputs,daemon=True)
    with os.fdopen(reader,'rb',buffering=0) as touch, app['open_frame'](run) as frame, contextlib.closing(app['DamageWatch']()) as watch:
        thread.start()
        try:
            rc=app['interact'](display,front,touch,frame,ui,children,3,font,'播放面板  ›',False,True,watch,bus,rear)
            thread.join(4)
            assert not errors,errors
            assert rc==0 and not thread.is_alive()
        finally:os.close(writer)


if __name__=='__main__':
    root=Path(sys.argv[1]).resolve()
    if '--installed' in sys.argv[2:]:
        test['test'].__globals__['app']=runpy.run_path('/x08/apps/apple-music')
    test['isolate']()
    with tempfile.TemporaryDirectory(dir='/tmp',prefix='x08-web-') as temp:
        test['test'](root,Path(temp),exercise,PAGE,gpu='--gpu' in sys.argv[2:])
