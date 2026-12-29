"""Pass synthetic contacts through the kiosk to real Chrome on a private, offline X server."""
import contextlib, os, runpy, sys, tempfile, threading, time
from pathlib import Path

BASE=Path(__file__).resolve().parent
test=runpy.run_path(str(BASE/'apple-runtime-test.py'))

# Generated noise drives the HTML media pipeline into the isolated null sink.
# No external assets, account, physical input or sound device.
PAGE="""<!doctype html><meta charset=utf-8>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; media-src blob:">
<style>* {margin:0; padding:0} input,button{display:block;width:100vw;height:140px}</style>
<input autocomplete=off><button>Start</button><audio loop></audio>
<script>
const input=document.querySelector('input'), player=document.querySelector('audio');
input.oninput=()=>document.title='typed-'+input.value+'-end';
const n=8000*40, wave=new Uint8Array(44+n), v=new DataView(wave.buffer);
function tag(i,s){for(let j=0;j<s.length;j++)wave[i+j]=s.charCodeAt(j)}
tag(0,'RIFF');v.setUint32(4,36+n,true);tag(8,'WAVEfmt ');v.setUint32(16,16,true);
v.setUint16(20,1,true);v.setUint16(22,1,true);v.setUint32(24,8000,true);
v.setUint32(28,8000,true);v.setUint16(32,1,true);v.setUint16(34,8,true);
tag(36,'data');v.setUint32(40,n,true);
for(let j=44;j<wave.length;j++) wave[j]=108+Math.floor(Math.random()*41);
player.src=URL.createObjectURL(new Blob([wave],{type:'audio/wav'}));
let count=0;
const session=navigator.mediaSession;
function report(event){
  session.playbackState=player.paused?'paused':'playing';
  session.metadata=new MediaMetadata({title:'Test '+count, artist:'Local'});
  document.title='event-'+event+'-'+count+'-end';
}
for(const name of ['nexttrack','previoustrack','play','pause']){
 session.setActionHandler(name,async()=>{
  if(name=='nexttrack')count++;
  if(name=='previoustrack')count--;
  if(name=='pause')player.pause();
  if(name=='play')await player.play();
  report(name);
 });
}
document.querySelector('button').onclick=async()=>{await player.play();report('start')};
document.title='ready-x08';
</script>"""

def exercise(app,display,run,children,bus):
    import socket
    desk=runpy.run_path(str(BASE/'desktop.py'))
    music=desk['MusicSeat']()
    music.channel,peer=socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
    from PIL import ImageFont
    from Xlib import X
    from Xlib.display import Display
    font=ImageFont.truetype(app['FONT'],24)
    ui=app['overlays'](font)
    errors=[]
    panel=bytearray(4096000)
    rear=bytearray(4096000)
    large=threading.Event()
    clock_tick=threading.Event()
    knob_tick=threading.Event()
    left,top,right,bottom=app['player_module']().METER
    restored=threading.Event()
    returning_web=threading.Event()
    paint=app['paint']
    def observed(fb,img,x,y):
        n=paint(fb,img,x,y)
        if img.size==(1280,800):large.set()
        # Normal playback now updates the moving knob and elapsed text in
        # two small patches. A full meter redraw is reserved for seeking.
        if large.is_set() and left<=x<x+img.width<=right and top<=y<y+img.height<=bottom:
            if y<=top+21<y+img.height and img.height<bottom-top:
                knob_tick.set()
            if x==left and y<=top+58<y+img.height and img.width<right-left:
                clock_tick.set()
        return n
    def exposed(front,y,bottom):
        n=app['reveal'](front,y,bottom)
        if (large.is_set() or returning_web.is_set()) and (y,bottom)==(64,800):
            assert rear[259]==255 and front[259]==0
            restored.set()
        return n
    app['interact'].__globals__['reveal']=exposed
    app['interact'].__globals__['paint']=observed
    reader,writer=os.pipe()
    def send(x,y):
        for event in [(3,0,y),(3,1,1279-x),(1,330,1),(0,0,0),(1,330,0),(0,0,0)]:
            os.write(writer,app['EVENT'].pack(0,0,*event))
    def run_inputs():
        tracker=Display()
        root=tracker.screen().root
        key=tracker.intern_atom('_NET_WM_NAME')
        windows=tracker.intern_atom('_NET_CLIENT_LIST')
        def wait_for(title,timeout=3):
            start=time.monotonic()
            while time.monotonic()-start<timeout:
                prop=root.get_full_property(windows,X.AnyPropertyType)
                for wid in prop.value if prop else []:
                    window=tracker.create_resource_object('window',int(wid))
                    current=window.get_full_property(key,X.AnyPropertyType)
                    if current and title in current.value.decode(errors='replace'):
                        return round((time.monotonic()-start)*1000)
                time.sleep(.025)
            raise TimeoutError(title)
        try:
            wait_for('ready-x08',12)
            time.sleep(.7)
            send(240,120)
            send(1180,32)
            for x,y in [(49,575),(777,510),(1220,708),(840,762),(259,510)]:
                send(x,y)
                time.sleep(.14)
            wait_for('typed-q83-end')
            print('PASS keyboard input and backspace',flush=True)
            send(262,760)
            for point in [(875,640),(935,455),(755,550),(155,550),(1055,455),(112,364),(1130,60)]:
                send(*point)
            wait_for('typed-q83你好-end',7)
            time.sleep(.5)
            assert tracker.get_selection_owner(tracker.intern_atom('CLIPBOARD'))==X.NONE
            print('PASS Chinese phrase through editor, paste, clipboard cleared',flush=True)
            privacy=bytes([37])*4096000
            def park_web(playing):
                send(1130,32)
                send(887,32)
                assert music.receive(4)=='home'
                if playing:
                    assert music.state[:3]==('Test 0','Local','Playing')
                else:
                    assert music.state==('网页已保留','','Stopped',(),'轻点这里继续浏览')
                    assert music.command(b'q')
                panel[:]=rear[:]=privacy
                send(405,276)  # An old contact here would start the test media.
                send(60,32)
                time.sleep(.16)
                assert panel==rear==privacy
                restored.clear()
                returning_web.set()
                start=time.monotonic()
                assert music.command(b'f')
                event=music.receive(3)
                while event=='home':event=music.receive(3)
                assert event=='front' and restored.wait(3)
                elapsed=round((time.monotonic()-start)*1000)
                returning_web.clear()
                assert not large.is_set() and panel!=privacy and rear!=privacy
                time.sleep(.25)
                wait_for('event-play-0-end' if playing else 'typed-q83你好-end')
                print('PASS same web page directly restored, playing',playing,'ms',elapsed,flush=True)
            large.clear()
            park_web(False)
            clock_tick.clear()
            knob_tick.clear()
            restored.clear()
            send(405,276)
            wait_for('event-start-0-end')
            time.sleep(1)
            print('PASS page playing',flush=True)
            import dbus
            connection=dbus.bus.BusConnection('unix:path='+str(bus))
            name,=[n for n in connection.list_names() if n.startswith('org.mpris.MediaPlayer2.')]
            def properties():
                return connection.call_blocking(name,'/org/mpris/MediaPlayer2',
                    'org.freedesktop.DBus.Properties','GetAll','s',('org.mpris.MediaPlayer2.Player',),timeout=.5)
            state=app['player_module']().snapshot(properties())
            assert state['artist']=='Local' and state['length']==40 and state['status']=='Playing'
            for x,expected in [(725,'nexttrack-1'),(455,'previoustrack-0'),(588,'pause-0'),(588,'play-0')]:
                send(x,30)
                ms=wait_for('event-'+expected+'-end')
                print('PASS',expected,'contact to browser acknowledgement ms',ms,flush=True)
                time.sleep(.25)
            start=time.monotonic()
            send(232,30)
            assert large.wait(6)
            print('open panel ms',round((time.monotonic()-start)*1000),flush=True)
            assert clock_tick.wait(3) and knob_tick.is_set()
            print('PASS playing progress updates time and knob separately',flush=True)
            send(888,570)
            wait_for('event-pause-0-end')
            time.sleep(.45)
            assert properties()['PlaybackStatus']=='Paused'
            send(891,397)
            time.sleep(.75)
            value=properties()['Position']
            print('seek us',int(value),flush=True)
            assert 19500000<value<20500000
            # Starting at 50%, move left, and commit only on release.
            for ev in [(3,0,401),(3,1,388),(1,330,1),(0,0,0),
                       (3,1,469),(0,0,0),(3,1,544),(0,0,0)]:
                os.write(writer,app['EVENT'].pack(0,0,*ev))
            time.sleep(.35)
            assert int(properties()['Position'])==int(value)
            for ev in [(1,330,0),(0,0,0)]:os.write(writer,app['EVENT'].pack(0,0,*ev))
            time.sleep(.55)
            assert 9800000<properties()['Position']<10200000
            print('PASS drag preview and release at 25%',flush=True)
            send(888,570)
            wait_for('event-play-0-end')
            time.sleep(.6)
            assert properties()['PlaybackStatus']=='Playing'
            import subprocess,json
            def volume():
                sinks=json.loads(subprocess.check_output(['pactl','--format=json','list','sink-inputs'],timeout=3))
                bridge,=[s for s in sinks if s['client'] is None]
                browser,=[s for s in sinks if s['client'] is not None and not s['corked']]
                assert bridge['sink']!=browser['sink']
                assert all(v['value']==65536 for v in bridge['volume'].values())
                return round(100*max(v['value'] for v in browser['volume'].values())/65536)
            initial=volume()
            send(598,574)
            time.sleep(.65)
            assert volume()==initial-5
            send(1184,575)
            time.sleep(.65)
            assert volume()==initial
            print('PASS private stream volume down and restore',flush=True)
            send(1055,563)
            wait_for('event-nexttrack-1-end')
            time.sleep(.6)
            send(727,563)
            wait_for('event-previoustrack-0-end')
            time.sleep(.6)
            large.clear()
            start=time.monotonic()
            send(883,67)
            assert music.receive(4)=='home'
            assert music.state[:3]==('Test 0','Local','Playing')
            start_pos,length=music.timing
            assert length==40
            print('PASS minimize to desktop ms',round((time.monotonic()-start)*1000),flush=True)
            # A camera or the desktop replaces both planes. Taps made there
            # must never reach a browser when this seat is next foregrounded.
            panel[:]=rear[:]=privacy
            send(1100,72)
            send(588,30)
            def controls(x,title,status):
                code=desk['mini_action']((x,455))
                assert music.command(code)
                end=time.monotonic()+4
                while time.monotonic()<end:
                    assert music.poll()==0
                    if music.state[0]==title and music.state[2]==status:return
                    time.sleep(.03)
                raise TimeoutError('mini player response')
            pos=int(properties()['Position'])
            time.sleep(1.25)
            assert int(properties()['Position'])-pos>=800000
            limit=time.monotonic()+2
            while time.monotonic()<limit and music.timing[0]<=start_pos:
                music.poll()
                time.sleep(.03)
            assert music.timing[0]>start_pos
            controls(1056,'Test 1','Playing')
            controls(840,'Test 0','Playing')
            controls(948,'Test 0','Paused')
            paused=music.timing
            time.sleep(1.08)
            assert music.poll()==0 and paused==music.timing
            print('PASS desktop timeline advances and freezes on pause',flush=True)
            controls(948,'Test 0','Playing')
            assert music.command(b'q')
            assert properties()['PlaybackStatus']=='Paused'
            time.sleep(.4)
            assert panel==rear==privacy
            print('PASS continuous position, background transport, Muse audio handoff, untouched planes',flush=True)
            music.poll()
            controls(948,'Test 0','Playing')
            start=time.monotonic()
            assert music.command(b'f')
            event=music.receive(3)
            while event=='home':event=music.receive(3)
            assert event=='front'
            assert large.wait(4)
            assert properties()['PlaybackStatus']=='Playing' and rear==privacy and panel!=privacy
            print('PASS same browser and playback session resumed ms',round((time.monotonic()-start)*1000),flush=True)
            time.sleep(.4)
            start=time.monotonic()
            send(128,75)
            assert restored.wait(3)
            print('PASS reveal web plane ms',round((time.monotonic()-start)*1000),flush=True)
            print('PASS panel metadata, progress, pause, seek, resume, next, previous, back',flush=True)
            large.clear()
            park_web(True)
            assert properties()['PlaybackStatus']=='Playing'
            connection.close()
        except BaseException as exc:errors.append(exc)
        finally:
            send(60,30)
            if errors:
                music.channel.shutdown(socket.SHUT_RDWR)
                time.sleep(.25)
                send(60,30)
            tracker.close()
    thread=threading.Thread(target=run_inputs,daemon=True)
    with os.fdopen(reader,'rb',buffering=0) as touch, app['open_frame'](run) as frame, contextlib.closing(app['DamageWatch']()) as watch:
        thread.start()
        try:
            code=app['interact'](display,panel,touch,frame,ui,children,3,font,'播放面板  ›',
                                 '--gpu' in sys.argv,True,watch,bus,rear,peer)
            thread.join(3)
            if errors:raise errors[0]
            assert code==0 and not thread.is_alive()
        finally:
            peer.close()
            music.finish()
            os.close(writer)

if __name__=='__main__':
    root=Path(sys.argv[1]).resolve()
    test['isolate']()
    with tempfile.TemporaryDirectory(dir='/tmp',prefix='x08-control-') as td:
        test['test'](root,Path(td),exercise,PAGE,gpu='--gpu' in sys.argv)
