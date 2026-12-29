"""Offline integration tests. A private memory plane and local socket only."""
from pathlib import Path
import os, socket, subprocess, sys, tempfile, time, unittest
sys.path.insert(0,str(Path(__file__).resolve().parent))
from session import Session, play_request

def row(i,kind='songs'):
    return dict(ref=f'{i:024x}',type=kind,available=True,title=f'曲目 {i}',subtitle='海岸',duration=212)

class Music:
    def __init__(self):
        self.calls=[]
        self.state=dict(status='Stopped',volume=34)
    def close(self):pass
    def call(self,op,args):
        if op=='music.status':return self.state.copy()
        self.calls.append((op,args))
        if op=='ime.commit':return len(args['raw'])
        if op=='ime.query':return ['你','呢','泥']
        if op=='music.control':return self.state.copy()
        assert op=='music.collection',op
        k=args['kind']
        if k=='play':
            self.state=dict(status='Playing',volume=34,generation=3,playerId='test',ref=args['ref'],
                title='曲目 1',artist='海岸',length=212,position=1,canSeek=True,canPrevious=True,canNext=True)
        if k=='queue':
            return dict(code='ok',rows=[dict(row(i),slot=i-1) for i in range(1,8)],position=0,total=7)
        if k=='lyrics':
            off=args.get('offset',0)
            # Keep the second row under the test tap while playback advances.
            return dict(code='ok',lines=[[1000+off*9000,'灯火']],more=1 if off==0 else 0)
        if k=='artwork':return dict(code='ok',tones=['341433','ff5166','52237f'],album='海上')
        if k=='mode':return {'code':'ok',args['key']:args['value']}
        off=args.get('offset',0)
        return dict(code='ok',rows=[row(i+off,k if k in ('artists','albums','playlists') else 'songs')
                       for i in range(1,13)],more=12 if not off else 0)

class Checks(unittest.TestCase):
    def test_continuation(self):
        page=dict(rows=[row(1),row(2),dict(row(3),available=False)],more=12,query=dict(kind='mine',term='海'))
        req=play_request(page,0)
        self.assertEqual(req['following'],[row(2)['ref']])
        self.assertEqual(req['source'],dict(kind='mine',term='海',offset=12))
        with self.assertRaises(ValueError):play_request(page,2)
        page['query']=dict(kind='recent')
        self.assertNotIn('source',play_request(page,0))

    def test_poll_boost_is_bounded_to_selection_and_tail(self):
        wire,peer=socket.socketpair()
        with wire,peer:
            m=Music()
            s=Session(wire,m,m)
            samples=iter([('Playing',20,120),('Playing',117,120),
                          ('Paused',118,120),('Playing',29,30)])
            def read(*_):
                status,pos,length=next(samples)
                return dict(status=status,position=pos,length=length)
            delays=[]
            def wait(delay):
                delays.append(delay)
                if len(delays)==4:s.end.set()
            m.call=read
            s.wake.wait=wait
            s.poll()
            self.assertEqual(delays,[.25,.08,.25,.25])
            s.close()

    def test_failed_selection_releases_status_boost(self):
        wire,peer=socket.socketpair()
        with wire,peer:
            m=Music()
            s=Session(wire,m,m)
            def fail(*_):
                self.assertTrue(s.selecting)
                return dict(code='unavailable')
            m.call=fail
            with self.assertRaises(ValueError):
                s.action('play',dict(kind='play'),s.page_id)
            self.assertFalse(s.selecting)
            self.assertTrue(s.wake.is_set())
            s.close()

    def test_details_racing_play_ack_retry_only_while_current(self):
        wire,peer=socket.socketpair()
        with wire,peer:
            m=Music()
            s=Session(wire,m,m)
            s.track=('live',7)
            calls=[]
            def read(op,args):
                calls.append(args['kind'])
                if len(calls)==1:return dict(code='limited')
                if len(calls)==3:s.track=('live',8)
                return dict(code='ok')
            m.call=read
            events=[]
            s.emit=lambda **msg:events.append(msg)
            s.details(s.track)
            self.assertEqual(calls,['artwork','artwork','lyrics'])
            self.assertEqual(events,[dict(art=dict(code='ok'),generation=7)])
            s.close()

    def test_stale(self):
        wire,peer=socket.socketpair()
        with wire,peer:
            m=Music()
            s=Session(wire,m,m)
            s.page=dict(id=40)
            s.route('pick',dict(id=39,index=0))
            s.route('jump',dict(id=28,index=0))
            s.track=('new',2)
            s.action('seek',.3,('old',1))
            s.action('next',0,('new',1))
            s.catalog('tab',0,-1)
            self.assertEqual(m.calls,[])
            s.close()

    def test_buffering_is_bounded_and_only_for_live_players(self):
        wire,peer=socket.socketpair()
        with wire,peer:
            m=Music()
            s=Session(wire,m,m)
            s.track=('test',3)
            s.switch_until=20
            original=dict(active=True,playerId='test',status='Playing',generation=3,position=9)
            self.assertTrue(s.buffering(original,9))
            pending=dict(active=True,status='Paused',generation=4,position=8)
            self.assertTrue(s.buffering(pending,10))
            gap=dict(active=True,status='Stopped')
            self.assertTrue(s.buffering(gap,11))
            self.assertTrue(s.buffering(gap,18))
            self.assertFalse(s.buffering(gap,20))
            self.assertFalse(s.buffering(dict(pending,status='Playing'),21))
            self.assertEqual(s.switch_until,0)
            self.assertFalse(s.buffering(dict(gap,active=False),22))
            self.assertFalse(s.buffering(dict(pending,generation=3),23))
            s.close()

    def test_queue_cursor_and_modes(self):
        class LaterPage(Music):
            def call(self,op,args):
                if args.get('kind')=='queue':
                    return dict(code='ok',rows=[dict(row(3),slot=18)],position=18,total=19,repeat=1,shuffle=1)
                return super().call(op,args)
        wire,peer=socket.socketpair()
        with wire,peer:
            m=LaterPage()
            s=Session(wire,m,m)
            s.track=('test',3)
            s.queued(s.track)
            self.assertEqual(s.queue['offset'],18)
            self.assertEqual(s.queue['repeat'],2)
            self.assertEqual(s.queue['shuffle'],1)
            s.queued(('old',3),0)
            self.assertEqual(s.queue['offset'],18)
            s.close()

    def test_pause_preserves_only_matching_clock(self):
        import runpy
        from types import SimpleNamespace
        kiosk=runpy.run_path(str(Path(__file__).resolve().parents[1]/'apps/apple-music'))
        seat=SimpleNamespace(native=True)
        prev=dict(service='local',track='track',title='曲目',artist='海岸',length=212,pos=56,status='Playing')
        pause=dict(prev,status='Paused',length=604800,pos=0,enabled={'PlayPause'})
        def read(**fields):
            p=SimpleNamespace(read=lambda:dict(pause,**fields))
            return kiosk['TwilightSeat'].snapshot(seat,p,prev)
        self.assertEqual(read()['pos'],56)
        self.assertEqual(read(length=0)['length'],212)
        self.assertNotIn('SetPosition',read()['enabled'])
        for k in ('service','track','title','artist'):
            self.assertEqual(read(**{k:'different'})['pos'],0)
        self.assertEqual(read(status='Playing')['pos'],0)

    def test_resume_fallback_rechecks_the_private_player(self):
        import runpy
        from types import SimpleNamespace
        kiosk=runpy.run_path(str(Path(__file__).resolve().parents[1]/'apps/apple-music'))
        seat=SimpleNamespace(native=True,catalog=True,generation=4)
        state=dict(service='local',track='track',title='曲目',artist='海岸',length=0,status='Paused',enabled={'PlayPause'})
        calls=[]
        player=SimpleNamespace(read=lambda:state.copy(),rpc=lambda *args:calls.append(args))
        def toggle():
            return kiosk['TwilightSeat'].change(seat,b'["toggle", null, 4]',player,state)
        self.assertIsNone(toggle())
        self.assertEqual(calls,[('org.mpris.MediaPlayer2.Player','Play')])
        player.read=lambda:dict(state,status='Playing')
        self.assertEqual(toggle(),b'changed')
        player.read=lambda:dict(state,track='other')
        self.assertEqual(toggle(),b'changed')
        self.assertEqual(len(calls),1)

    @unittest.skipUnless(os.environ.get('SLINT_TEST_PLAYER'),'set SLINT_TEST_PLAYER to the built executable')
    def test_window(self):
        player=os.environ['SLINT_TEST_PLAYER']
        m=Music()
        with tempfile.TemporaryFile() as fb:
            fb.truncate(1280*800*4)
            wire,peer=socket.socketpair()
            service=Session(wire,m,m)
            with subprocess.Popen([player,'--surface'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                pass_fds=(peer.fileno(),fb.fileno()),env=dict(os.environ,
                TWILIGHT_PLANE=str(fb.fileno()),TWILIGHT_MUSIC=str(peer.fileno()))) as proc:
                peer.close()
                service.start()
                def wait(condition):
                    end=time.monotonic()+3
                    while not condition():
                        self.assertIsNone(proc.poll())
                        if time.monotonic()>end:self.fail(str(m.calls[-3:]))
                        time.sleep(.03)
                    time.sleep(.15)
                def tap(x,y):
                    for k in [0,2]:
                        proc.stdin.write(f'{k} {x} {y}\n'.encode())
                        proc.stdin.flush()
                        time.sleep(.07)
                def called(k):
                    wait(lambda:any(a.get('kind',a.get('action'))==k for _,a in m.calls))
                def snap(name):
                    if os.environ.get('SLINT_TEST_SHOTS'):
                        from PIL import Image
                        fb.seek(0)
                        im=Image.frombytes('RGBA',(800,1280),fb.read()).transpose(Image.Transpose.ROTATE_270)
                        im.save(Path(os.environ['SLINT_TEST_SHOTS'])/(name+'.png'))
                try:
                    self.assertEqual(proc.stdout.readline(),b'ready\n')
                    time.sleep(.2);snap('welcome')
                    tap(475,387);called('songs');snap('songs')
                    tap(742,60);wait(lambda:service.page['query'].get('offset')==12)
                    tap(650,60);wait(lambda:service.page['id']==1)
                    tap(110,244);called('albums');snap('albums')
                    tap(460,157);called('children')
                    tap(460,157);called('play')
                    wait(lambda:service.track==('test',3))
                    wait(lambda:any(a.get('kind')=='lyrics' and a.get('offset')==1 for _,a in m.calls))
                    tap(457,732);time.sleep(.5);snap('lyrics')
                    tap(833,520);called('seek')
                    self.assertAlmostEqual(next(a['value'] for _,a in m.calls if a.get('action')=='seek'),10/212,places=5)
                    tap(1132,70);time.sleep(.2);snap('queue')
                    tap(900,235);called('jump')
                    tap(111,656);called('mode')
                    tap(301,656);called('toggle')
                    tap(414,656);called('next')
                    tap(180,656);called('previous')
                    tap(233,726);called('volume')
                    tap(1190,70);time.sleep(.5)
                    tap(1020,65);tap(693,658);time.sleep(.3);snap('ime')
                    wait(lambda:any(op=='ime.query' for op,_ in m.calls))
                    tap(105,373);time.sleep(.15);tap(782,739);called('mine')
                    self.assertEqual(next(a['term'] for _,a in m.calls if a.get('kind')=='mine'),'你')
                    tap(100,574)
                    self.assertEqual(proc.wait(timeout=3),0)
                finally:
                    if proc.poll() is None:proc.terminate()
                    service.close()

if __name__=='__main__':unittest.main()
