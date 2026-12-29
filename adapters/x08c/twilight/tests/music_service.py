"""Offline service + kiosk IPC. No hardware, browser process, account or media."""
from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
import os
from pathlib import Path
import runpy
import select
import socket
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'service'))
import music

KIOSK = ROOT.parent / 'apps' / 'apple-music'
if os.environ.get('X08_TEST_STAGED_KIOSK')=='1':
    KIOSK = ROOT / 'apple-music'
app = runpy.run_path(str(KIOSK))
Seat = app['TwilightSeat']
scope = Seat.background.__globals__


def playing():
    return dict(status='Playing', title='测试标题', artist='测试艺人', length=180, pos=27,
                service='private', track='/session/1',
                enabled={'PlayPause', 'Next', 'Previous', 'SetPosition'})


class MusicTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.spawn = Mock(side_effect=AssertionError('unexpected browser launch'))
        for change in (patch.multiple(music, KIOSK=KIOSK, DISPLAY=self.root/'display', _spawn=self.spawn),
                       patch.dict(scope, HOME=self.root, local_landing=lambda: 'https://music.apple.com/cn/search',
                                  stream_volume=Mock(return_value=32))):
            change.start()
            self.addCleanup(change.stop)
        self.executor = ThreadPoolExecutor(max_workers=3)
        self.addCleanup(self.executor.shutdown)
        self.service = music.Music()
        self.addCleanup(self.service.close)
        self.call = self.service.call

    def channels(self):
        # Darwin does not implement AF_UNIX SOCK_SEQPACKET. A connected
        # datagram pair retains message boundaries for this local test.
        try:
            parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        except OSError:
            parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.addCleanup(parent.close)
        self.addCleanup(child.close)
        child.settimeout(3)
        self.spawn.side_effect = None
        self.proc = Mock()
        self.proc.wait.return_value = 0
        self.proc.poll.return_value = None
        self.spawn.return_value = (parent, self.proc)
        return child

    def launch(self, page='search'):
        return self.executor.submit(self.call, 'music.browse', {'page': page})

    def authorize(self, peer):
        peer.send(b'ready')
        self.assertEqual(peer.recv(128),b'paint')
        with music.DISPLAY.open('rb') as lock, self.assertRaises(BlockingIOError):
            fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_readahead_only_requests_missing_runs_from_the_original_working_set(self):
        evicted = music._evicted
        self.assertEqual(list(evicted([1,1,0,1,1,1,0,1],[0,0,0,1,0,1,1,0])),
                         [(0,2),(4,1),(7,1)])
        self.assertEqual(list(evicted([1,0,0],[1,0,1])),[])
        self.assertEqual(list(evicted([3,1,1],[2,2,2])),[(0,3)])

    def test_single_use_preview_preserves_expiry_and_requires_same_profile(self):
        self.root.chmod(0o700)
        path=self.root/'preview'
        def landing():
            state=music._Landing()
            state.profile=self.root
            return state
        a=landing()
        a.accept(dict(epoch=a.epoch,landing=True),dict(code='ok',signed=True,region='us',
            edition='a'*64,rows=[dict(ref='b'*24,title='First',type='songs')]))
        a.handoff(path)
        self.assertNotIn('b'*24,path.read_text())
        b=landing()
        b.resume(path)
        self.assertFalse(path.exists())
        self.assertEqual(b.current(),a.current())
        self.assertEqual(b.expires,a.expires)
        self.assertFalse(b.handles)
        for reason in ('corrupt','expired','profile','mode'):
            a.handoff(path)
            c=landing()
            if reason=='corrupt':path.write_bytes(b'{')
            if reason=='expired':path.write_text(path.read_text().replace(str(a.expires),'1'))
            if reason=='profile':c.profile=self.root/'other'
            if reason=='mode':path.chmod(0o644)
            c.resume(path)
            self.assertIsNone(c.current())
            self.assertFalse(path.exists())

    def test_cold_first_page_is_explicit_bounded_and_display_only(self):
        landing = self.service._landing
        landing.profile = self.root
        self.root.chmod(0o700)
        def roundtrip(peer, args, result):
            request = self.executor.submit(self.call,'music.collection',args)
            seq = json.loads(peer.recv(4096)[1:])[0]
            peer.send(b'D'+json.dumps([seq,result]).encode())
            return request.result(timeout=2)
        def songs(peer, ref, **args):
            row = dict(type='songs',title='Test',ref=ref,available=True,hasCover=True,id='private')
            return roundtrip(peer,dict(kind='songs',**args),dict(code='ok',region='us',signed=True,
                             rows=[row],edition='e'*64))
        def home():
            return self.call('music.status',{'landing':True}).get('landing')
        peer = self.channels()
        first = songs(peer,'a'*24)
        self.assertNotIn('edition',first)
        image = 'data:image/jpeg;base64,/9j/abcd'
        roundtrip(peer,dict(kind='thumbs',refs=['a'*24]),dict(code='ok',covers={'a'*24:image}))
        self.service._disconnect()
        self.assertNotIn('landing',self.call('music.status',{}))
        self.assertNotIn('landing',self.service.poll())
        cached = home()
        self.assertEqual(cached['tag'],first['tag'])
        self.assertEqual(cached['rows'][0]['cover'],image)
        for key in ('id','ref','edition'):
            self.assertNotIn(key,cached['rows'][0])
        cached['rows'][0].clear()
        self.assertEqual(home()['rows'][0]['title'],'Test')
        self.spawn.assert_called_once()
        peer = self.channels()
        again = songs(peer,'b'*24)
        self.assertEqual(first['tag'],again['tag'])
        self.assertEqual(again['rows'][0]['cover'],image)
        self.assertEqual(again['rows'][0]['ref'],'b'*24)
        self.assertNotIn('cover',songs(peer,'c'*24,refresh=True)['rows'][0])
        self.service._disconnect()
        with patch.object(self.service,'_browse',return_value=None):
            self.call('music.browse',dict(page='home'))
        self.assertIsNone(home())
        with self.assertRaises(ValueError):
            self.call('music.status',{'landing':1})

    def test_landing_forgets_stale_thumb_access_expired_profile_or_wrong_region(self):
        cached=music._Landing()
        cached.profile=self.root
        self.root.chmod(0o700)
        row=dict(type='songs',ref='a'*24,title='A',hasCover=True)
        ok=dict(code='ok',rows=[row],signed=True,region='us',edition='e'*64)
        for reason in ('expired','profile','login','denied','subscription','region','logout','empty'):
            job=dict(epoch=cached.epoch,landing=True)
            cached.accept(job,ok.copy())
            self.assertIsNotNone(cached.current())
            if reason=='expired':
                cached.expires=0
            elif reason=='profile':
                self.root.chmod(0o755)
            elif reason=='region':
                cached.accept({},dict(code='ok',region='de',signed=True))
            elif reason=='logout':
                cached.accept({},dict(code='ok',region='us',signed=False))
            elif reason=='empty':
                cached.accept(job,dict(code='ok',region='us',signed=True,rows=[]))
            else:
                cached.accept({},dict(code=reason))
            self.assertIsNone(cached.current())
            self.root.chmod(0o700)
            cached.accept(job,ok.copy())
            cached.covers(dict(covers={'a'*24:'data:image/jpeg;base64,/9j/abc'}))
            self.assertIsNone(cached.current())
            self.assertFalse(cached.handles)

    def test_thumbnails_never_launch_the_browser_or_hold_the_play_slot(self):
        thumbs = dict(kind='thumbs',refs=['a'*24])
        self.assertEqual(self.call('music.collection',thumbs)['code'],'missing')
        self.spawn.assert_not_called()
        peer = self.channels()
        query = self.executor.submit(self.call,'music.collection',dict(kind='songs'))
        page = json.loads(peer.recv(4096)[1:])[0]
        peer.send(b'D'+json.dumps([page,dict(code='ok',rows=[])]).encode())
        self.assertEqual(query.result(timeout=2)['rows'],[])
        batch = self.executor.submit(self.call,'music.collection',thumbs)
        seq,req=json.loads(peer.recv(2048)[1:])
        self.assertEqual(req,thumbs)
        self.assertEqual(self.call('music.collection',thumbs)['code'],'limited')
        song = self.executor.submit(self.call,'music.collection',dict(kind='play',ref='a'*24))
        pick = json.loads(peer.recv(2048)[1:])[0]
        peer.send(b'D'+json.dumps([pick,dict(code='ok')]).encode())
        self.assertEqual(song.result(timeout=2)['code'],'ok')
        self.assertFalse(batch.done())
        jpeg='data:image/jpeg;base64,/9j/AA=='
        peer.send(b'D'+json.dumps([seq,dict(code='ok',covers={'a'*24:jpeg,'b'*24:'file://no'})]).encode())
        self.assertEqual(batch.result(timeout=2)['covers'],{'a'*24:jpeg})

    def test_queue_commands_only_address_the_live_track(self):
        query = dict(kind='queue',generation=2)
        self.assertEqual(self.call('music.collection',query)['code'],'missing')
        self.spawn.assert_not_called()
        peer = self.channels()
        page = self.executor.submit(self.call,'music.collection',dict(kind='songs'))
        seq = json.loads(peer.recv(4096)[1:])[0]
        peer.send(b'B'+json.dumps(['A','artist','Playing',[],1,95,43,2]).encode())
        peer.send(b'D'+json.dumps([seq,dict(code='ok',rows=[])]).encode())
        self.assertEqual(page.result(timeout=2)['code'],'ok')
        for stale in [dict(kind='mode',generation=1,key='repeat',value=2),
                      dict(kind='jump',generation=3,slot=0,ref='a'*24)]:
            self.assertEqual(self.call('music.collection',stale)['code'],'missing')
        job = self.executor.submit(self.call,'music.collection',query)
        seq,args = json.loads(peer.recv(2048)[1:])
        self.assertEqual(args,query)
        peer.send(b'D'+json.dumps([seq,dict(code='ok',position=0,total=1,rows=[],shuffle=0)]).encode())
        self.assertEqual(job.result(timeout=2)['total'],1)

    def test_native_player_id_is_ephemeral_and_independent_of_track_generation(self):
        self.assertNotIn('playerId',self.call('music.status',{}))
        ids = set()
        for _ in range(2):
            peer=self.channels()
            page=self.executor.submit(self.call,'music.collection',dict(kind='songs'))
            seq=json.loads(peer.recv(1024)[1:])[0]
            peer.send(b'B'+json.dumps(['','','Stopped',[],0,0,None,0]).encode())
            peer.send(b'D'+json.dumps([seq,dict(code='ok',rows=[])]).encode())
            page.result(timeout=2)
            state=self.call('music.status',{})
            self.assertTrue(state['active'] and state['native'])
            self.assertRegex(state['playerId'],r'^[0-9a-f]{24}$')
            ids.add(state['playerId'])
            peer.send(b'S'+json.dumps(['A','B','Playing',[],1,95,43,2]).encode())
            self.assertEqual(self.call('music.status',{})['playerId'],state['playerId'])
            self.assertNotIn('playerId',self.call('music.control',dict(action='stop')))
            self.assertEqual(peer.recv(32),b'x')
            self.assertNotIn('playerId',self.call('music.status',{}))
        self.assertEqual(len(ids),2)

    def test_play_passes_page_and_refresh_with_independent_cancellation(self):
        peer=self.channels()
        card=dict(ref='a'*24,type='songs',title='A',subtitle='B',duration=95,available=True)
        for request in [dict(kind='songs',offset=12),dict(kind='songs',refresh=True)]:
            lookup=self.executor.submit(self.call,'music.collection',request)
            page=json.loads(peer.recv(1024)[1:])[0]
            peer.send(b'S'+json.dumps(['A','B','Playing',[],1,95,43,2]).encode())
            play=dict(kind='play',ref=card['ref'],following=[card['ref']]*2,
                      source=dict(kind='songs',offset=12))
            choice=self.executor.submit(self.call,'music.collection',play)
            pick,args=json.loads(peer.recv(1024)[1:])
            self.assertEqual(args,play)
            with self.assertRaises(ValueError):
                self.call('music.collection',play)
            if request.get('refresh'):
                self.call('music.cancel',{})
                self.assertEqual(lookup.result(timeout=1),dict(code='cancelled'))
                peer.send(b'D'+json.dumps([page,dict(code='login')]).encode())
            peer.send(b'D'+json.dumps([pick,dict(code='ok',rows=[card])]).encode())
            self.assertEqual(choice.result(timeout=1),dict(code='ok',signed=False,more=0))
            if not request.get('refresh'):
                self.assertFalse(lookup.done())
                peer.send(b'D'+json.dumps([page,dict(code='ok',rows=[])]).encode())
                self.assertEqual(lookup.result(timeout=1)['rows'],[])
            self.assertEqual(self.call('music.status',{})['ref'],card['ref'])
        self.spawn.assert_called_once_with('native')

    def test_queue_read_cannot_occupy_the_write_slot_or_outlive_generation(self):
        peer=self.channels()
        first=self.executor.submit(self.call,'music.collection',dict(kind='songs'))
        seq=json.loads(peer.recv(1024)[1:])[0]
        peer.send(b'B'+json.dumps(['A','B','Playing',[],1,95,43,2]).encode())
        peer.send(b'D'+json.dumps([seq,dict(code='ok',rows=[])]).encode())
        first.result(timeout=1)
        view=dict(kind='queue',generation=2)
        for action in (dict(kind='play',ref='a'*24), dict(kind='mode',generation=2,key='repeat',value=1),
                       dict(kind='jump',generation=2,slot=0,ref='a'*24),None):
            read=self.executor.submit(self.call,'music.collection',view)
            old=json.loads(peer.recv(1024)[1:])[0]
            if action:
                write=self.executor.submit(self.call,'music.collection',action)
                seq,args=json.loads(peer.recv(1024)[1:])
                self.assertEqual(args,action)
                self.assertEqual(self.call('music.collection',view),dict(code='limited'))
            else:
                peer.send(b'S'+json.dumps(['C','B','Playing',[],1,95,43,3]).encode())
            self.assertEqual(read.result(timeout=1),dict(code='missing'))
            peer.send(b'D'+json.dumps([old,dict(code='login')]).encode())
            if action:
                peer.send(b'D'+json.dumps([seq,dict(code='ok')]).encode())
                self.assertEqual(write.result(timeout=1)['code'],'ok')
        self.spawn.assert_called_once_with('native')

    def test_queue_reads_pass_a_page_and_yield_to_writes_on_the_same_player(self):
        peer=self.channels()
        def request(args):
            pending=self.executor.submit(self.call,'music.collection',args)
            seq,actual=json.loads(peer.recv(1024)[1:])
            self.assertEqual(actual,args)
            return pending,seq
        def answer(seq,**fields):
            peer.send(b'D'+json.dumps([seq,dict(code='ok',**fields)]).encode())
        page,first=request(dict(kind='songs',offset=12))
        peer.send(b'B'+json.dumps(['A','B','Playing',[],1,95,43,2]).encode())
        view=dict(kind='queue',generation=2)
        queue,seq=request(view)
        self.assertEqual(self.call('music.collection',view),dict(code='limited'))
        answer(seq,rows=[],position=0,total=1,repeat=2)
        self.assertEqual(queue.result(timeout=1)['repeat'],2)
        self.assertFalse(page.done())
        old,stale=request(view)
        pick,write=request(dict(kind='play',ref='a'*24))
        self.assertEqual(old.result(timeout=1),dict(code='missing'))
        answer(stale,rows=[],position=0,total=1)
        answer(write)
        self.assertEqual(pick.result(timeout=1)['code'],'ok')
        self.assertFalse(page.done())
        answer(first,rows=[])
        self.assertEqual(page.result(timeout=1)['rows'],[])
        self.spawn.assert_called_once_with('native')

    def test_cancelling_parallel_reads_does_not_disconnect_or_release_new_waiters(self):
        peer=self.channels()
        page=self.executor.submit(self.call,'music.collection',dict(kind='songs'))
        first=json.loads(peer.recv(1024)[1:])[0]
        peer.send(b'B'+json.dumps(['A','B','Playing',[],1,95,43,2]).encode())
        view=dict(kind='queue',generation=2)
        queue=self.executor.submit(self.call,'music.collection',view)
        old=json.loads(peer.recv(1024)[1:])[0]
        player=self.call('music.status',{})['playerId']
        self.call('music.cancel',{})
        for job in (page,queue):
            self.assertEqual(job.result(timeout=1),dict(code='cancelled'))
        fresh=self.executor.submit(self.call,'music.collection',view)
        new=json.loads(peer.recv(1024)[1:])[0]
        for seq in (first,old):
            peer.send(b'D'+json.dumps([seq,dict(code='login')]).encode())
        peer.send(b'D'+json.dumps([new,dict(code='ok',position=0,total=1)]).encode())
        self.assertEqual(fresh.result(timeout=1)['total'],1)
        self.assertEqual(self.call('music.status',{})['playerId'],player)
        self.spawn.assert_called_once_with('native')

    def test_transport_waits_for_a_short_drain_but_never_targets_a_replacement_track(self):
        peer=self.channels()
        page=self.executor.submit(self.call,'music.collection',dict(kind='songs'))
        seq=json.loads(peer.recv(1024)[1:])[0]
        def status(generation):
            return json.dumps(['A','B','Playing',['PlayPause'],1,95,43,generation]).encode()
        peer.send(b'B'+status(2))
        peer.send(b'D'+json.dumps([seq,dict(code='ok',rows=[])]).encode())
        page.result(timeout=1)
        lock=self.service._io
        for generation in (2,3):
            waiting=threading.Event()
            def acquire(*args,**kwargs):
                waiting.set()
                return lock.acquire(*args,**kwargs)
            # Pause the old reader at the point where it owns the I/O lock.
            with patch.object(self.service,'_io',Mock(acquire=acquire,release=lock.release)):
                with lock:
                    command=self.executor.submit(self.call,'music.control',dict(action='toggle'))
                    self.assertTrue(waiting.wait(1))
                    peer.send(b'S'+status(generation))
                if generation==2:
                    self.assertEqual(json.loads(peer.recv(512)),['toggle',None,2])
                    peer.send(b'R'+status(2))
                    self.assertEqual(command.result(timeout=1)['generation'],2)
                else:
                    with self.assertRaisesRegex(ValueError,'曲目已更新'):
                        command.result(timeout=1)
                self.assertFalse(music.select.select([peer],[],[],0)[0])

    def test_play_timeout_retires_player_even_with_a_newer_page_read(self):
        peer=self.channels()
        lookup=self.executor.submit(self.call,'music.collection',dict(kind='songs'))
        seq=json.loads(peer.recv(1024)[1:])[0]
        peer.send(b'D'+json.dumps([seq,dict(code='ok',rows=[])]).encode())
        lookup.result(timeout=1)
        play=self.executor.submit(self.call,'music.collection',dict(kind='all',ref='a'*24))
        pick=json.loads(peer.recv(1024)[1:])[0]
        read=self.executor.submit(self.call,'music.collection',dict(kind='history'))
        self.assertGreater(json.loads(peer.recv(1024)[1:])[0],pick)
        peer.send(b'D'+json.dumps([pick,dict(code='timeout')]).encode())
        self.assertEqual(play.result(timeout=1)['code'],'timeout')
        self.assertEqual(read.result(timeout=1)['code'],'network')
        self.assertNotIn('playerId',self.call('music.status',{}))
        self.spawn.assert_called_once_with('native')

    def test_detail_after_artwork_can_wait_for_reader_but_rechecks_the_generation(self):
        peer = self.channels()
        page = self.executor.submit(self.call,'music.collection',dict(kind='songs'))
        seq = json.loads(peer.recv(1024)[1:])[0]
        def status(generation):
            return json.dumps(['A','B','Playing',[],1,95,43,generation]).encode()
        peer.send(b'B'+status(2))
        peer.send(b'D'+json.dumps([seq,dict(code='ok',rows=[])]).encode())
        page.result(timeout=2)
        lock = self.service._io
        for generation in (2,3):
            waiting = threading.Event()
            def acquire(*args,**kwargs):
                self.assertFalse(self.service._guard.locked())
                waiting.set()
                return lock.acquire(*args,**kwargs)
            query = dict(kind='lyrics',generation=2)
            with lock:
                with patch.object(self.service,'_io',Mock(acquire=acquire,release=lock.release)):
                    job = self.executor.submit(self.call,'music.collection',query)
                    self.assertTrue(waiting.wait(1))
                    peer.send(b'S'+status(generation))
            if generation==2:
                seq,args = json.loads(peer.recv(512)[1:])
                self.assertEqual(args,query)
                peer.send(b'D'+json.dumps([seq,dict(code='ok',signed=True,lines=[[0,'abc']])]).encode())
                self.assertEqual(job.result(timeout=2)['code'],'ok')
            else:
                self.assertEqual(job.result(timeout=2)['code'],'missing')
            self.assertFalse(music.select.select([peer],[],[],0)[0])

    def test_artwork_and_lyrics_are_bound_to_current_native_generation(self):
        art = dict(kind='artwork',generation=2)
        lyrics = dict(kind='lyrics',generation=2)
        self.assertEqual(self.call('music.collection',art)['code'],'missing')
        self.spawn.assert_not_called()
        peer = self.channels()
        query = self.executor.submit(self.call,'music.collection',dict(kind='songs'))
        page = json.loads(peer.recv(4096)[1:])[0]
        status = json.dumps(['song','artist','Playing',['PlayPause'],1,95,43,2]).encode()
        peer.send(b'B'+status)
        self.assertEqual(self.call('music.status',{})['generation'],2)
        result = self.executor.submit(self.call,'music.collection',art)
        seq,args=json.loads(peer.recv(512)[1:])
        self.assertEqual(args,art)
        self.assertEqual(self.call('music.collection',lyrics)['code'],'limited')
        jpeg='data:image/jpeg;base64,/9j/'+'A'*256
        peer.send(b'D'+json.dumps([seq,dict(code='ok',signed=True,jacket=jpeg,lines=[[0,'abc']])]).encode())
        self.assertEqual(result.result(timeout=2),dict(code='ok',signed=True,jacket=jpeg,album=''))
        self.assertNotIn('jacket',self.call('music.status',{}))
        self.assertFalse(query.done())
        result = self.executor.submit(self.call,'music.collection',lyrics)
        seq,args = json.loads(peer.recv(512)[1:])
        peer.send(b'S'+json.dumps(['song2','artist','Playing',[],1,101,43,3]).encode())
        peer.send(b'D'+json.dumps([seq,dict(code='ok',signed=True,lines=[[0,'abc']])]).encode())
        self.assertEqual(result.result(timeout=2)['code'],'missing')
        peer.send(b'D'+json.dumps([page,dict(code='ok',rows=[])]).encode())
        self.assertEqual(query.result(timeout=2)['rows'],[])
        self.assertEqual(self.call('music.collection',lyrics)['code'],'missing')
        self.assertNotIn('lines',self.call('music.status',{}))

    def test_native_lookup_does_not_own_display_or_block_media(self):
        peer = self.channels()
        query = self.executor.submit(self.call,'music.collection',dict(kind='songs'))
        packet = peer.recv(4096)
        self.spawn.assert_called_once_with('native')
        self.assertEqual(packet[:1],b'Q')
        seq, args = json.loads(packet[1:])
        self.assertEqual(args, {'kind':'songs','offset':0})
        self.assertFalse(music.DISPLAY.exists())
        status = json.dumps(['song','artist','Playing',['PlayPause'],1,95,43,2]).encode()
        peer.send(b'B'+status)
        self.assertTrue(self.call('music.status', {})['canPause'])
        with self.assertRaises(ValueError):
            self.call('music.collection',dict(kind='history'))
        with self.assertRaisesRegex(ValueError,'暂停'):
            self.call('music.browse',dict(page='home'))
        # Stale messages cannot release a new waiter. Media commands run
        # while a metadata request is in flight.
        peer.send(b'D'+json.dumps([seq+100,{'code':'ok'}]).encode())
        ctrl=self.executor.submit(self.call,'music.control',{'action':'toggle'})
        self.assertEqual(json.loads(peer.recv(512)),['toggle',None,2])
        peer.send(b'R'+status.replace(b'Playing',b'Paused'))
        self.assertEqual(ctrl.result(timeout=1)['status'],'Paused')
        self.assertFalse(query.done())
        peer.send(b'D'+json.dumps([seq,{'code':'subscription','signed':True,
            'region':'us','raw':'sensitive','rows':[]}]).encode())
        self.assertEqual(query.result(timeout=2),dict(code='subscription',signed=True,region='us'))
        self.assertFalse(music.DISPLAY.exists())

    def test_collection_waits_on_the_socket_without_holding_io(self):
        peer=self.channels()
        channel=self.spawn.return_value[0]
        select_ready=music.select.select
        listening=threading.Event()
        def observe(read,write,errors,timeout):
            if read==[channel] and timeout>0:
                self.assertFalse(self.service._io.locked())
                listening.set()
            return select_ready(read,write,errors,timeout)
        with patch.object(music.select,'select',side_effect=observe):
            for args in [dict(kind='songs'),dict(kind='play',ref='a'*24),
                         dict(kind='thumbs',refs=['a'*24])]:
                listening.clear()
                job=self.executor.submit(self.call,'music.collection',args)
                seq=json.loads(peer.recv(1024)[1:])[0]
                self.assertTrue(listening.wait(1))
                peer.send(b'D'+json.dumps([seq,dict(code='ok',covers={})]).encode())
                self.assertEqual(job.result(timeout=1)['code'],'ok')

    def test_verified_selection_wakes_the_real_clock_before_the_next_periodic_poll(self):
        peer=self.channels()
        seat=Seat(self.spawn.return_value[0],'native')
        lib=seat.catalog=music._CATALOG['Library']()
        self.addCleanup(lib.close)
        ref='a'*24
        lib.refs[ref]=(dict(id='1',type='songs'),dict(ref=ref,type='songs',title='A'))
        confirmed=threading.Event()
        def select_song(args):
            confirmed.set()
            return dict(code='ok')
        lib._read=select_song
        player=Mock()
        player.read.side_effect=lambda: playing() if confirmed.is_set() else None
        player.rpc.return_value=27812422
        task=self.executor.submit(seat.background,player,None,[],None)
        try:
            self.assertEqual(peer.recv(2048)[:1],b'B')
            peer.settimeout(.6)
            peer.send(b'Q'+json.dumps([1,dict(kind='play',ref=ref)]).encode())
            packets=[peer.recv(2048) for _ in range(2)]
            replies={p[:1]:p[1:] for p in packets}
            self.assertEqual(json.loads(replies[b'D'])[1]['code'],'ok')
            state,generation=music._snapshot(replies[b'S'])
            self.assertEqual(generation,2)
            self.assertEqual(state['title'],playing()['title'])
            self.assertEqual(state['positionMs'],27812)
            self.assertEqual(player.read.call_count,2)
        finally:
            peer.send(b'x')
            self.assertFalse(task.result(timeout=2))

    def test_clock_not_yet_published_at_sdk_ack_is_retried_before_normal_tick(self):
        peer=self.channels()
        seat=Seat(self.spawn.return_value[0],'native')
        lib=seat.catalog=music._CATALOG['Library']()
        self.addCleanup(lib.close)
        ref='a'*24
        lib.refs[ref]=(dict(id='1',type='songs'),dict(ref=ref,type='songs',title='A'))
        lib._read=lambda args:dict(code='ok')
        player=Mock()
        player.read.side_effect=[None,None,None,playing(),playing(),playing()]
        player.rpc.return_value=27812422
        task=self.executor.submit(seat.background,player,None,[],None)
        try:
            self.assertEqual(peer.recv(2048)[:1],b'B')
            peer.settimeout(.7)
            peer.send(b'Q'+json.dumps([1,dict(kind='play',ref=ref)]).encode())
            packets=[peer.recv(2048) for _ in range(2)]
            replies={p[:1]:p[1:] for p in packets}
            self.assertEqual(json.loads(replies[b'D'])[1]['code'],'ok')
            state,generation=music._snapshot(replies[b'S'])
            self.assertEqual((state['status'],state['positionMs'],generation),('Playing',27812,2))
            self.assertGreaterEqual(player.read.call_count,4)
        finally:
            peer.send(b'x')
            self.assertFalse(task.result(timeout=2))

    def test_only_independent_selection_can_pass_the_stop_confirmation_gap(self):
        peer=self.channels()
        seat=Seat(self.spawn.return_value[0],'native')
        seat.catalog=Mock()
        player=Mock()
        previous=playing()
        select_ready=music.select.select
        for kind in ('play','all','jump','queue','mode','lyrics','transport'):
            seat.catalog.reset_mock()
            packet=b'Q'+json.dumps([1,dict(kind=kind,ref='a'*24)]).encode()
            if kind=='transport':
                packet=json.dumps(['toggle',None,1]).encode()
            peer.send(packet)
            player.read.side_effect=[None,None,None,dict(previous,status='Stopped')]
            def poll(read,write,errors,timeout):
                return select_ready(read,write,errors,0)
            with patch.object(scope['select'],'select',side_effect=poll) as wait, \
                    patch.object(scope['time'],'sleep'):
                result=seat.snapshot(player,previous)
            self.assertEqual(result['status'],'Stopped')
            self.assertEqual([call.args[-1] for call in wait.call_args_list],[.09,.20,.36])
            if kind in ('play','all'):
                seat.catalog.submit.assert_called_once_with(seat.channel,packet[1:])
                self.assertFalse(select_ready([seat.channel],[],[],0)[0])
            else:
                seat.catalog.submit.assert_not_called()
                self.assertEqual(seat.channel.recv(2048),packet)

    def test_temporary_session_gaps_do_not_split_track_or_hide_real_stop(self):
        seat=Seat(None,'native')
        a=playing()
        stop=dict(a,status='Stopped')
        pause=dict(a,status='Paused')
        other=dict(a,track='/session/2')
        seat.report(a,30)
        generation=seat.generation
        player=Mock()
        with patch.object(scope['time'],'sleep') as wait:
            player.read.side_effect=[None,stop,pause]
            state=seat.snapshot(player,a)
            seat.report(state,30)
            self.assertEqual((state['status'],seat.generation),('Paused',generation))
            self.assertEqual(wait.call_count,2)
            player.read.side_effect=[None,other]
            seat.report(seat.snapshot(player,state),30)
            self.assertEqual(seat.generation,generation+1)
            player.read.side_effect=[stop]*4
            self.assertEqual(seat.snapshot(player,other),stop)
            player.read.side_effect=[None]
            self.assertIsNone(seat.snapshot(player,None))
            player.read.side_effect=[None]
            self.assertIsNone(Seat(None,'home').snapshot(player,a))

    def test_gapless_clock_reset_never_rewinds_previous_lyrics_or_splits_next_song(self):
        peer=self.channels()
        seat=Seat(self.spawn.return_value[0],'native')
        lib=seat.catalog=music._CATALOG['Library']()
        self.addCleanup(lib.close)
        old=dict(playing(),pos=179)
        early=dict(old,pos=0)
        label=dict(early,title='第二首',track='/session/2')
        new=dict(label,pos=1,length=197)
        player=Mock()
        player.rpc.return_value=1155000
        player.read.side_effect=[old,early,early,label,new,new,new]
        task=self.executor.submit(seat.background,player,None,[],None)
        try:
            start=peer.recv(2048)
            self.assertEqual(start[:1],b'B')
            self.assertEqual(music._snapshot(start[1:])[0]['position'],179)
            os.write(lib._notify,b'1')
            peer.settimeout(.8)
            update=peer.recv(2048)
            self.assertEqual(update[:1],b'S')
            state,generation=music._snapshot(update[1:])
            self.assertEqual((state['title'],state['length'],state['positionMs'],generation),
                             ('第二首',197,1155,2))
        finally:
            peer.send(b'x')
            self.assertFalse(task.result(timeout=2))

    def test_queue_hint_defers_only_verified_stale_duration_even_at_second_one(self):
        seat=Seat(None,'native')
        lib=seat.catalog=music._CATALOG['Library']()
        self.addCleanup(lib.close)
        old=dict(playing(),length=197,pos=196)
        seat.report(old,1)
        mixed=dict(old,title='B',pos=1)
        rows=[dict(type='songs',id='2',title='B',slot=1,duration=206)]
        args=dict(kind='queue',generation=seat.generation)
        lib._result(args,dict(code='ok',rows=rows,total=2,position=0,shuffle=0,repeat=0),{})
        self.assertTrue(seat.waiting_for_title(old,mixed,10))
        self.assertTrue(seat.waiting_for_title(old,mixed,10.1))
        self.assertFalse(seat.waiting_for_title(old,dict(mixed,length=206),10.2))
        self.assertFalse(seat.waiting_for_title(old,dict(mixed,title='C'),11))
        self.assertTrue(seat.waiting_for_title(old,mixed,12))
        self.assertTrue(seat.waiting_for_title(old,mixed,14))
        self.assertFalse(seat.waiting_for_title(old,mixed,15.1))
        seat.generation+=1
        self.assertFalse(seat.waiting_for_title(old,mixed,15))

    def test_handoff_only_defers_an_uncommanded_native_tail_reset_for_a_bounded_time(self):
        seat=Seat(None,'native')
        old=dict(playing(),pos=178)
        reset=dict(old,pos=0)
        for a,b in [(None,reset),(old,None),(playing(),reset),(old,dict(reset,status='Paused')),
                    (old,dict(reset,status='Stopped')),(old,dict(reset,service='other')),
                    (old,dict(reset,pos=35)),(dict(old,length=30,pos=29),reset),
                    (dict(old,length=604800,pos=604799),reset),
                    (old,dict(reset,title='第二首',length=197))]:
            self.assertFalse(seat.waiting_for_title(a,b,3))
        self.assertFalse(Seat(None,'home').waiting_for_title(old,reset,3))
        self.assertTrue(seat.waiting_for_title(old,reset,4))
        self.assertTrue(seat.waiting_for_title(old,dict(reset,pos=1),5.7))
        self.assertFalse(seat.waiting_for_title(old,dict(reset,pos=1),5.9))
        label=dict(reset,title='下一首')
        self.assertTrue(seat.waiting_for_title(old,label,6))
        self.assertFalse(seat.waiting_for_title(old,label,6.1))

    def test_distinct_recordings_can_share_title_and_artist_at_a_queue_boundary(self):
        old=dict(playing(),pos=179)
        for changed in (dict(length=237),dict(artist='第二位艺人')):
            seat=Seat(None,'native')
            reset=dict(old,pos=0)
            following=dict(reset,**changed)
            seat.report(old,24)
            self.assertTrue(seat.waiting_for_title(old,reset,10))
            self.assertTrue(seat.waiting_for_title(old,dict(following,length=0),10.1))
            self.assertTrue(seat.waiting_for_title(old,following,10.2))
            self.assertFalse(seat.waiting_for_title(old,following,10.3))
            seat.report(following,24)
            self.assertEqual(seat.generation,2)
            self.assertFalse(seat.waiting_for_title(old,dict(following,pos=1),11))

    def test_seek_to_tail_does_not_disable_the_imminent_natural_handoff(self):
        seat=Seat(None,'native')
        seat.catalog=Mock()
        seat.catalog.transport.return_value=None
        old=dict(playing(),pos=179)
        seat.report(old,24)
        with patch.object(scope['time'],'monotonic',return_value=5):
            self.assertIsNone(seat.change(b'["seek",0,1]',None,old))
            self.assertFalse(seat.waiting_for_title(old,dict(old,pos=0),5.1))
            self.assertIsNone(seat.change(b'["seek",0.999,1]',None,old))
            self.assertTrue(seat.waiting_for_title(old,dict(old,pos=0),5.2))

    def test_seek_during_handoff_is_serviced_immediately_and_late_reset_is_accepted(self):
        peer=self.channels()
        seat=Seat(self.spawn.return_value[0],'native')
        lib=seat.catalog=music._CATALOG['Library']()
        self.addCleanup(lib.close)
        lib.transport=Mock(return_value=None)
        old=dict(playing(),pos=179)
        reset=dict(old,pos=0)
        checking=threading.Event()
        player=Mock()
        player.rpc.return_value=18000
        def early():
            checking.set()
            return reset
        sequence=iter([lambda:old,early,lambda:old])
        player.read.side_effect=lambda:next(sequence,lambda:reset)()
        task=self.executor.submit(seat.background,player,None,[],None)
        try:
            self.assertEqual(peer.recv(2048)[:1],b'B')
            os.write(lib._notify,b'1')
            self.assertTrue(checking.wait(.7))
            peer.settimeout(.7)
            peer.send(json.dumps(['seek',0,1]).encode())
            reply=peer.recv(2048)
            self.assertEqual(reply[:1],b'R')
            self.assertEqual(music._snapshot(reply[1:])[0]['position'],179)
            lib.transport.assert_called_once_with('seek',0,old)
            packet=peer.recv(2048)
            self.assertEqual(packet[:1],b'S')
            state,generation=music._snapshot(packet[1:])
            self.assertEqual((state['positionMs'],generation),(18,1))
        finally:
            peer.send(b'x')
            self.assertFalse(task.result(timeout=2))

    def test_unbounded_mpris_duration_never_reports_a_week_or_accepts_a_seek(self):
        seat=Seat(None,'native')
        player=Mock()
        unknown=dict(playing(),length=604800)
        state,gen=music._snapshot(seat.report(unknown,31))
        self.assertEqual((state['length'],state['position'],state['canSeek']),(0,0,False))
        self.assertTrue(state['canPause'])
        self.assertEqual(seat.change(json.dumps(['seek',.5,gen]),player,unknown),b'unsupported')
        player.send.assert_not_called()
        self.assertEqual(unknown['length'],604800)
        self.assertIn('SetPosition',unknown['enabled'])
        finite,new=music._snapshot(seat.report(playing(),31))
        self.assertEqual((finite['length'],finite['position'],finite['canSeek']),(180,27,True))
        self.assertNotEqual(gen,new)

    def test_subsecond_clock_must_agree_with_whole_second_snapshot(self):
        seat=Seat(None,'native')
        player=Mock()
        player.rpc.return_value=27812422
        payload=seat.report(playing(),30,player)
        state,_=music._snapshot(payload)
        self.assertEqual((state['positionMs'],state['position']),(27812,27))
        for value in (True,27812.4,-1,118120):
            with self.assertRaises(ValueError):
                music._snapshot(json.dumps(json.loads(payload)[:-1]+[value]))
        player.rpc.return_value=2000000000
        self.assertNotIn('positionMs',music._snapshot(seat.report(playing(),30,player))[0])

    def test_only_native_verified_clock_uses_sdk_transport(self):
        seat=Seat(None,'native')
        player=Mock()
        seat.catalog=Mock()
        seat.catalog.transport.return_value=None
        current=playing()
        _,gen=music._snapshot(seat.report(current,30))
        for action,value in [('seek',.5),('toggle',None),('previous',None),('next',None)]:
            self.assertIsNone(seat.change(json.dumps([action,value,gen]),player,current))
            seat.catalog.transport.assert_called_with(action,value,current)
        self.assertEqual(seat.change(json.dumps(['seek',.6,gen+1]),player,current),b'changed')
        self.assertEqual(seat.change(json.dumps(['seek',.6,gen]),player,dict(current,enabled=set())),b'unsupported')
        self.assertEqual(seat.catalog.transport.call_count,4)
        player.send.assert_not_called()

    def test_mse_startup_preserves_pending_art_until_length_is_known(self):
        peer=self.channels()
        card=dict(ref='b'*24,type='songs',title='Piece',subtitle='Pianist',duration=180,available=True)
        picked=self.executor.submit(self.call,'music.collection',{'kind':'songs'})
        seq=json.loads(peer.recv(512)[1:])[0]
        peer.send(b'D'+json.dumps([seq,{'code':'ok','rows':[card]}]).encode())
        self.assertEqual(picked.result(timeout=3)['rows'][0]['ref'],card['ref'])
        play=self.executor.submit(self.call,'music.collection',{'kind':'play','ref':card['ref']})
        seq=json.loads(peer.recv(512)[1:])[0]
        peer.send(b'D'+json.dumps([seq,{'code':'ok','rows':[card],'preview':False}]).encode())
        self.assertEqual(play.result(timeout=3)['code'],'ok')
        seat=Seat(None,'native')
        song=dict(playing(),title='Piece')
        peer.send(b'S'+seat.report(dict(song,length=604800),31))
        self.assertNotIn('ref',self.call('music.status',{}))
        peer.send(b'S'+seat.report(song,31))
        self.assertEqual(self.call('music.status',{})['ref'],card['ref'])

    def test_verified_selection_joins_composer_but_expires_on_media_change(self):
        for reply_first in (True,False):
            peer = self.channels()
            initial=self.executor.submit(self.call,'music.collection',{'kind':'songs'})
            seq=json.loads(peer.recv(512)[1:])[0]
            card=dict(ref='b'*24,type='songs',title='Piece',subtitle='Pianist',
                      duration=180,available=True,cover='data:image/jpeg;base64,/9j/AA==')
            peer.send(b'D'+json.dumps([seq,{'code':'ok','rows':[card]}]).encode())
            self.assertEqual(initial.result(timeout=3)['rows'],[card])
            picked=self.executor.submit(self.call,'music.collection',{'kind':'play','ref':card['ref']})
            seq=json.loads(peer.recv(512)[1:])[0]
            reply=b'D'+json.dumps([seq,{'code':'ok','rows':[card],'preview':True}]).encode()
            def report(generation):
                return b'S'+json.dumps(['Piece','Composer','Playing',['PlayPause'],2,29,35,generation]).encode()
            for raw in ([reply,report(3)] if reply_first else [report(3),reply]):peer.send(raw)
            self.assertTrue(picked.result(timeout=3)['preview'])
            for _ in range(2):
                s=self.call('music.status',{})
                self.assertEqual((s['artist'],s['cover'],s['ref'],s['preview']),
                                 ('Pianist',card['cover'],card['ref'],True))
            peer.send(report(4))
            s=self.call('music.status',{})
            self.assertEqual(s['artist'],'Composer')
            self.assertNotIn('cover',s)
            self.call('music.control',{'action':'stop'})
            self.assertEqual(peer.recv(32),b'x')

    def test_cancel_and_reenter_ignores_stale_reply(self):
        peer = self.channels()
        def lookup():
            fut=self.executor.submit(self.call,'music.collection',{'kind':'recent'})
            return fut, json.loads(peer.recv(2048)[1:])[0]
        first, seq = lookup()
        self.call('music.cancel',{})
        self.assertEqual(first.result(timeout=2),dict(code='cancelled'))
        second, new = lookup()
        self.assertGreater(new,seq)
        for code, number in [('login',seq),('ok',new)]:
            peer.send(b'D'+json.dumps([number,{'code':code,'rows':[], 'signed':True}]).encode())
        self.assertEqual(second.result(timeout=2),dict(code='ok',signed=True,rows=[],more=0))
        self.spawn.assert_called_once()

    def test_native_malformed_rejected_before_launch(self):
        for raw in (dict(kind='play',ref='url'), dict(kind='find',term=''),dict(kind='home'),
                    dict(kind='albums',command='anything'), dict(kind='songs',offset=False)):
            with self.assertRaises(ValueError):
                self.call('music.collection',raw)
        self.assertEqual(self.call('music.collection',dict(kind='play',ref='a'*24)),{'code':'missing'})
        self.spawn.assert_not_called()

    def test_status_is_local_and_validates_calls(self):
        idle = self.call('music.status', {})
        self.assertEqual(idle, self.service.poll())
        self.assertTrue(idle['available'])
        self.assertFalse(idle['active'])
        self.assertIsNone(self.service.poll())
        self.assertIsNone(idle['volume'])
        for op, args in [
            ('run', {}), ('music.status', {'extra': None}), ('music.browse', {'page':'https://invalid/'}),
            ('music.browse', {'page':[]}), ('music.browse', {'page':'home', 'url':'private'}),
            ('music.cancel', {'x':1}), ('music.control', {'action':'exec'}),
            ('music.control', {'action':'stop', 'value':1}), ('music.control', {'action':'seek', 'value':True}),
            ('music.control', {'action':'seek', 'value':1.2}), ('music.control', {'action':'seek', 'value':float('nan')}),
            ('music.control', {'action':'volume', 'value':-1}), ('music.control', {'action':'volume', 'value':101}),
        ]:
            with self.subTest(op=op, args=args), self.assertRaises(ValueError):
                self.call(op, args)
        self.spawn.assert_not_called()
        self.service.close()
        with self.assertRaises(ValueError):
            self.call('music.status', {})

    def test_master_level_before_opening_music_does_not_start_the_player(self):
        levels = self.service._levels = Mock()
        levels.status.return_value = 16
        levels.increase.side_effect = lambda: setattr(levels.status,'return_value',21)
        levels.set_level.side_effect = lambda value: setattr(levels.status,'return_value',value)
        before = self.call('music.status',dict(landing=True))
        self.assertFalse(before['active'])
        self.assertEqual(before['volume'],16)
        self.assertGreater(before['volumeAt'],0)
        levels.increase()
        hardware = self.service.poll()
        self.assertEqual(hardware['volume'],21)
        self.assertGreater(hardware['volumeAt'],before['volumeAt'])
        touch = self.call('music.control',dict(action='volume',value=0))
        self.assertEqual(touch['volume'],0)
        self.assertGreater(touch['volumeAt'],hardware['volumeAt'])
        self.assertFalse(touch['active'])
        self.assertEqual(touch,self.call('music.status',{}))
        self.spawn.assert_not_called()
        levels.save.assert_called_once_with()

    def test_master_keys_and_touch_share_one_level_across_tracks(self):
        levels = self.service._levels = Mock()
        levels.status.return_value = 25
        levels.increase.side_effect = lambda: setattr(levels.status,'return_value',min(100,levels.status()+5))
        levels.decrease.side_effect = lambda: setattr(levels.status,'return_value',max(0,levels.status()-5))
        levels.set_level.side_effect = lambda n: setattr(levels.status,'return_value',n)
        peer = self.channels()
        seat = Seat(peer, 'home')
        launch = self.launch('home')
        self.authorize(peer)
        peer.send(b'front')
        peer.send(b'B'+seat.report(playing(),100))
        before = launch.result(timeout=3)
        self.assertEqual(before['volume'],25)
        self.assertEqual(self.service.poll(),before)
        self.assertIsNone(self.service.poll())
        levels.decrease()  # hardware key, including a press between render and tap
        self.assertEqual(self.service.poll()['volume'],20)
        levels.decrease()
        with self.service._io:
            ack = self.call('music.control',dict(action='volumeUp'))
        self.assertEqual(ack['volume'],20)
        self.assertGreater(ack['volumeAt'],before['volumeAt'])
        self.assertEqual(self.call('music.control',dict(action='volumeDown'))['volume'],15)
        self.assertEqual(self.call('music.control',dict(action='volume',value=0))['volume'],0)
        peer.send(b'S'+seat.report(dict(playing(),title='changed',track='/next'),100))
        self.assertEqual(self.service.poll()['volume'],0)
        self.assertIsNone(self.service.poll())
        levels.increase()
        self.assertEqual(self.service.poll()['volume'],5)
        self.assertEqual(levels.save.call_count,3)
        self.assertFalse(select.select([peer],[],[],0)[0])
        for bad in [dict(action='volumeUp',value=1),dict(action='volumeDown',extra=0)]:
            with self.assertRaises(ValueError):
                self.call('music.control',bad)
        levels.save.side_effect=OSError()
        with self.assertRaisesRegex(ValueError,'重启'):
            self.call('music.control',dict(action='volumeDown'))
        self.assertEqual(self.service.poll()['volume'],0)

    def test_browser_handoff_controls_poll_and_reentry(self):
        peer = self.channels()
        seat = Seat(peer, 'search')
        current = playing()
        player = Mock()
        player.read.side_effect = lambda: current.copy()
        def send(label, shown, fraction=None):
            if fraction is not None:
                current['pos'] = round(current['length']*fraction)
            elif label == '播放 / 暂停':
                current['status'] = 'Paused'
            return ''
        player.send.side_effect = send
        levels = self.service._levels = Mock()
        levels.status.return_value = 32
        levels.set_level.side_effect = lambda level: setattr(levels.status,'return_value',level)
        scope['stream_volume'].side_effect = AssertionError('not a stream gain')
        read, write = os.pipe()
        self.addCleanup(os.close, write)
        touch = os.fdopen(read, 'rb', buffering=0)
        self.addCleanup(touch.close)
        key = Mock(return_value=True)
        seat.configure(['bwrap','--','chrome','url'], self.root)
        first = self.launch()
        self.authorize(peer)
        peer.sendall(b'front')
        worker = self.executor.submit(seat.background, player, touch, [], key)
        state = first.result(timeout=3)
        self.assertNotIn('playerId',state)
        self.assertTrue(state['active'] and state['canPause'] and state['canSeek'])
        self.assertFalse(state['canPlay'])
        self.assertEqual((state['volume'],state['position']), (32,27))
        self.assertNotIn('private', json.dumps(state))
        self.assertEqual(self.service.poll(), state)
        self.assertIsNone(self.service.poll())
        for action, options in [('next',{}),('previous',{}),('seek',{'value':.25}),
                                ('volume',{'value':63}),('toggle',{})]:
            state = self.call('music.control', dict(action=action, **options))
        self.assertEqual((state['volume'],state['position'],state['status']), (63,45,'Paused'))
        self.assertTrue(state['canPlay'] and not state['canPause'])
        self.assertEqual([c.args[0] for c in player.send.call_args_list],
                         ['下一首','上一首','定位','播放 / 暂停'])
        self.assertEqual(self.service.poll(), state)
        os.write(write, b'touch')
        second = self.launch('library')
        self.assertTrue(worker.result(timeout=3))
        self.assertFalse(second.done())
        self.assertIsNone(self.service.poll())
        self.assertEqual(self.call('music.status', {}), state)
        key.assert_called_once_with('Home','Alt_L')
        self.assertIn('https://music.apple.com/cn/library/songs', (seat.folder/'index.html').read_text())
        self.call('music.cancel', {})
        self.assertEqual(peer.recv(128), b'cancel')
        current.update(status='Stopped',title='隐私内容',artist='隐私内容')
        worker = self.executor.submit(seat.background, player, touch, [], key)
        state = second.result(timeout=3)
        self.assertEqual(state['title']+state['artist'], '')
        self.assertFalse(state['canPlay'] or state['canPause'] or state['canSeek'])
        self.assertTrue(state['active'])
        self.assertFalse(self.call('music.control', {'action':'stop'})['active'])
        self.assertFalse(worker.result(timeout=3))
        self.spawn.assert_called_once_with('search')

    def test_racing_cancel_and_display_lock(self):
        peer = self.channels()
        ready = threading.Event()
        def spawn(page):
            ready.set()
            return self.spawn.return_value
        self.spawn.side_effect = spawn
        first = self.launch()
        self.assertTrue(ready.wait(1))
        with music.DISPLAY.open('ab') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with self.assertRaises(ValueError):
            self.call('music.browse', {'page':'home'})
        self.assertIsNone(self.service.poll())
        self.call('music.cancel', {})
        self.call('music.cancel', {})
        sensor = app['Touch'](0)
        sensor.channel = peer
        reader, writer = os.pipe()
        with os.fdopen(reader, 'rb') as touch, os.fdopen(writer, 'wb'):
            self.assertTrue(app['loading_back'](touch, sensor, 2))
        peer.send(b'')
        self.assertFalse(first.result(timeout=3)['active'])
        with music.DISPLAY.open('rb') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            peer=self.channels()
            busy=self.launch('home')
            peer.send(b'ready')
            with self.assertRaisesRegex(ValueError, '屏幕正忙'):
                busy.result(timeout=3)

    def test_cannot_paint_before_display_transfer(self):
        peer=self.channels()
        future=self.launch()
        peer.send(b'front')
        with self.assertRaisesRegex(ValueError,'音乐连接已断开'):
            future.result(timeout=3)
        self.assertFalse(self.call('music.status',{})['active'])

    def test_cancel_wins_during_surface_transfer(self):
        peer=self.channels()
        entered=threading.Event()
        release=threading.Event()
        class Focus:
            def __enter__(self):
                entered.set()
                release.wait(1)
            def __exit__(self,*args):
                pass
        self.service._focus=Focus
        future=self.launch()
        peer.send(b'ready')
        self.assertTrue(entered.wait(1))
        self.call('music.cancel',{})
        release.set()
        self.assertEqual(peer.recv(128),b'cancel')
        peer.send(b'')
        self.assertFalse(future.result(timeout=3)['active'])

    def test_poll_and_stale_generation(self):
        peer = self.channels()
        seat = Seat(peer, 'home')
        data = playing()
        packet = seat.report(data, 0)
        first = self.launch('home')
        self.authorize(peer)
        peer.send(b'front')
        peer.send(b'B'+packet)
        self.assertEqual(first.result(timeout=3)['volume'],0)
        self.service.poll()
        peer.send(b'S'+seat.report(dict(data,pos=33),None))
        self.assertEqual(self.service.poll()['position'],33)
        self.assertIsNone(self.service.poll())
        generation = seat.generation
        seat.report(dict(data,track='/session/2'),None)
        player = Mock()
        self.assertEqual(seat.change(json.dumps(['seek',.6,generation]),player,data),b'changed')
        player.send.assert_not_called()
        peer.send(b'S'+seat.report(dict(data,track='/session/2'),20))
        with self.assertRaisesRegex(ValueError, '曲目已更新'):
            self.call('music.control', {'action':'seek','value':.2})
        peer.send(b'S'+json.dumps(['private','artist','Playing',[],900,60,None,1]).encode())
        self.assertFalse(self.service.poll()['active'])

    def test_only_official_destinations_and_safe_failures(self):
        seat = Seat(None, 'home')
        cmd = ['bwrap','--','chrome',app['URL']]
        seat.configure(cmd,self.root)
        self.assertFalse(any('debugging' in arg for arg in cmd))
        for page, path in [('home',''),('search','cn/search'),('listen','cn/home'),('library','cn/library/songs')]:
            self.assertEqual(app['prepare_landing'](page)(lambda:None), app['URL']+path)
        self.assertFalse(seat.navigate('https://invalid/',Mock()))
        with patch.dict(scope, prepare_landing=lambda page:lambda poll:'https://invalid/'):
            self.assertFalse(seat.navigate('search',Mock()))
        self.spawn.side_effect = OSError('private stderr')
        with self.assertRaisesRegex(ValueError,'^音乐连接已断开，请重试$'):
            self.call('music.browse',{'page':'home'})

    def test_live_kiosk_avoids_duplicate_documents_without_resetting_chrome(self):
        for gpu in (False, True):
            flags=app['browser_flags'](gpu,twilight=True)
            traditional=app['browser_flags'](gpu)
            self.assertEqual([s for s in flags if s.startswith('--disable-features=')],
                             ['--disable-features=Translate,BackForwardCache'])
            self.assertEqual([s.replace(',BackForwardCache','').replace('67108864','16777216') for s in flags],traditional)
            self.assertIn('--disk-cache-size=67108864',flags)
            self.assertIn('--disk-cache-size=16777216',traditional)
            self.assertEqual('--use-angle=gles-egl' in flags,gpu)
            self.assertFalse({'--incognito','--no-sandbox','--disable-web-security'} & set(flags))
            background=app['browser_flags'](gpu,twilight=True,native=True)
            self.assertEqual(app['browser_size'](False),(app['PW'],app['PH']))
            self.assertIn('--window-size=640,400',background)
            self.assertIn('--blink-settings=imagesEnabled=false',background)
            self.assertNotIn('--blink-settings=imagesEnabled=false',flags)
            self.assertEqual('--use-angle=gles-egl' in background,gpu)

    def test_explicit_direct_preference_is_not_the_ip_cache(self):
        marker = self.root/'.music-us-direct'
        cache = self.root/'.music-storefront'
        cache.write_text('cn')
        self.assertFalse(app['direct_library']())
        marker.symlink_to(cache)
        self.assertFalse(app['direct_library']())
        marker.unlink()
        marker.write_text('https://untrusted.invalid/')
        marker.chmod(0o600)
        self.assertFalse(app['direct_library']())
        marker.write_bytes(b'')
        marker.chmod(0o644)
        self.assertFalse(app['direct_library']())
        marker.chmod(0o600)
        with patch('os.getuid',return_value=marker.stat().st_uid+1):
            self.assertFalse(app['direct_library']())
        self.assertTrue(app['direct_library']())
        os.link(marker, self.root/'another')
        self.assertFalse(app['direct_library']())

    def test_background_audio_entry_agrees_with_library_without_changing_sign_in(self):
        target=Seat(None,'native').start()(None)
        self.assertEqual(target,'https://music.apple.com/library/albums?l=zh-Hans')
        self.assertEqual(target,music._CATALOG['START'])
        self.assertEqual(app['LIBRARY_URL'],'https://music.apple.com/library/songs?l=zh-Hans')
        self.assertNotEqual(target,app['LIBRARY_URL'])

    def test_direct_entry_survives_panel_return_without_a_public_probe(self):
        marker = self.root/'.music-us-direct'
        marker.touch(mode=0o600)
        marker.chmod(0o600)
        target = 'https://music.apple.com/library/songs?l=zh-Hans'
        key = Mock(return_value=True)
        with patch.dict(scope,prepare_landing=Mock(side_effect=AssertionError('IP probe'))):
            for page in ('library','search','home','listen'):
                self.assertEqual(Seat(None,page).start()(None),target)
            seat = Seat(None,'search')
            self.assertEqual(seat.start()(None),target)
            cmd = ['/usr/bin/bwrap','--','chrome',target]
            seat.configure(cmd,self.root)
            self.assertFalse(any('proxy' in v or 'debugging' in v for v in cmd))
            marker.unlink()
            self.assertTrue(seat.navigate('search',key))
            self.assertFalse(seat.navigate('https://untrusted.invalid/',key))
            key.assert_not_called()
            self.assertTrue(seat.navigate('library',key))
            self.assertTrue(seat.navigate('library',key,reload=True))
            self.assertEqual(key.call_count,2)
            key.assert_called_with('Home','Alt_L')
            page = (seat.folder/'index.html').read_text()
            self.assertIn('0;url='+target+'"',page)
            self.assertNotIn('<script',page)
            self.assertNotIn('/cn',page)
        self.assertEqual(Seat(None,'search').start()(lambda:None),app['URL']+'cn/search')
        self.assertFalse((self.root/'.music-storefront').exists())

    def test_direct_sidebar_rejects_blank_overlay_and_unknown_geometry(self):
        import struct
        header = [100,7,2,24,1280,736,0,0,0,0,0,32,5120,0,
                  0xff0000,0xff00,0xff]+[0]*8
        with tempfile.TemporaryFile() as frame:
            frame.write(struct.pack('>25I',*header))
            frame.flush()
            nav=app['DirectNavigation'](None,frame)
            self.assertFalse(nav.select('search'))
            frame.truncate(100+1280*736*4)
            self.assertIsNone(nav.visible())
            frame.seek(100)
            frame.write(b'\xff'*1280*245*4)
            frame.flush()
            self.assertFalse(nav.select('home'))
            with patch.dict(scope,music_sidebar=Mock(return_value='other'),single_browser=lambda d:False):
                self.assertIsNone(nav.visible())
            with patch.dict(scope,music_sidebar=Mock(return_value='prompt'),single_browser=lambda d:True):
                self.assertFalse(nav.select('home'))
                self.assertFalse(nav.select('library'))

    def test_direct_navigation_never_acts_on_an_old_frame_or_region_prompt(self):
        nav=app['DirectNavigation'](None,None)
        nav.visible=Mock(return_value='search')
        nav.select=Mock(return_value=True)
        nav.wait('search',10,transition='search')
        for t in (10,11,12):
            self.assertFalse(nav.step(t))
        nav.visible.return_value=None
        self.assertFalse(nav.step(13))
        nav.visible.return_value='prompt'
        self.assertFalse(nav.step(14))
        self.assertFalse(nav.step(15))
        nav.visible.return_value='other'
        self.assertFalse(nav.step(16))
        self.assertFalse(nav.step(16.6))
        nav.visible.return_value=None
        self.assertFalse(nav.step(16.9))
        nav.visible.return_value='ready'
        self.assertFalse(nav.step(17.3))
        nav.select.assert_not_called()
        self.assertTrue(nav.step(18.3))
        self.assertFalse(nav.step(22))
        nav.visible.return_value='search'
        self.assertFalse(nav.step(30))
        self.assertIsNone(nav.pending)
        nav.select.assert_called_once_with('search')
        nav.wait('home',35)
        self.assertFalse(nav.step(81))
        self.assertIsNone(nav.pending)
        nav.wait('library',82)
        self.assertIsNone(nav.pending)
        nav.select.assert_called_once_with('search')

    def test_late_storefront_switch_must_settle_before_resuming_search(self):
        nav=app['DirectNavigation'](None,None)
        nav.visible=Mock(return_value='other')
        nav.select=Mock(return_value=True)
        nav.wait('search',0)
        for t in (0,4,7,9):
            self.assertFalse(nav.step(t))
        nav.visible.return_value='ready'
        self.assertFalse(nav.step(10))
        self.assertTrue(nav.step(11))
        self.assertFalse(nav.step(13))
        nav.visible.return_value='prompt'
        for t in (14,21,27):
            self.assertFalse(nav.step(t))
        nav.select.assert_called_once_with('search')
        nav.visible.return_value='other'
        for t in (30,31):self.assertFalse(nav.step(t))
        nav.visible.return_value='ready'
        self.assertFalse(nav.step(32))
        self.assertTrue(nav.step(33))
        nav.visible.return_value='search'
        self.assertFalse(nav.step(36))
        self.assertEqual(nav.select.call_count,2)
        self.assertIsNone(nav.pending)

    def test_direct_panel_shortcuts_reuse_web_app_and_cold_start_can_cancel(self):
        seat=Seat(None,'library')
        seat.direct=True
        nav=seat.nav=app['DirectNavigation'](None,None)
        nav.select=Mock(return_value=True)
        key=Mock()
        self.assertTrue(seat.navigate('search',key))
        self.assertTrue(seat.navigate('resume',key))
        nav.select.assert_called_once_with('search')
        # The user may have left search inside the website since last time.
        self.assertTrue(seat.navigate('search',key))
        self.assertEqual(nav.select.call_count,2)
        self.assertTrue(seat.navigate('listen',key))
        self.assertEqual(nav.select.call_count,3)
        key.assert_not_called()
        child=Mock()
        child.poll.return_value=None
        with patch.dict(scope,loading_back=Mock(return_value=True)):
            self.assertFalse(app['open_direct'](seat,None,None,None,None,child))

    def test_library_failure_uses_fresh_persistent_error_and_honors_touch(self):
        nav=app['DirectNavigation'](None,None)
        nav.visible=Mock(return_value='ready')
        with patch.dict(scope,library_retry_visible=Mock(return_value=True)):
            nav.wait('search',1)
            self.assertFalse(nav.library_failed(3))
            nav.wait('library',10,transition='ready')
            for t in (11,12,13):
                self.assertFalse(nav.library_failed(t))
            nav.visible.return_value='other'
            self.assertFalse(nav.library_failed(14))
            nav.visible.return_value='ready'
            self.assertFalse(nav.library_failed(15))
            self.assertFalse(nav.library_failed(15.2))
            self.assertTrue(nav.library_failed(16))
            self.assertFalse(nav.library_failed(17))
            nav.wait('library',20,transition='search')
            nav.visible.return_value='search'
            self.assertFalse(nav.library_failed(20))
            nav.visible.return_value='ready'
            self.assertFalse(nav.library_failed(21))
            nav.cancel()
            self.assertFalse(nav.library_failed(22))
            nav.wait('library',30)
            nav.visible.return_value='prompt'
            self.assertFalse(nav.library_failed(31))
            nav.cancel()  # manual contact always wins, even on a prompt
            nav.visible.return_value='ready'
            self.assertFalse(nav.library_failed(32))
            self.assertFalse(nav.library_failed(33))
            nav.wait('library',40)
            self.assertFalse(nav.library_failed(41))
            self.assertFalse(nav.library_failed(90))

    def test_library_survives_transient_storefront_without_clicking(self):
        nav=app['DirectNavigation'](None,None)
        nav.visible=Mock()
        nav.select=Mock(side_effect=AssertionError('no website input'))
        retry=Mock(return_value=True)
        with patch.dict(scope,library_retry_visible=retry):
            nav.wait('library',7)
            for t,kind in [(9.8,'other'),(11.9,'prompt'),(14,'prompt'),(16.1,'other')]:
                nav.visible.return_value=kind
                self.assertFalse(nav.library_failed(t))
                self.assertFalse(nav.show_library)
            retry.assert_not_called()
            nav.visible.return_value='ready'
            self.assertFalse(nav.library_failed(16.7))
            self.assertTrue(nav.library_failed(17.6))
            self.assertFalse(nav.library_failed(18.5))
            nav.wait('library',20)
            nav.visible.return_value='prompt'
            for t in (21,23,26.5):
                self.assertFalse(nav.library_failed(t))
            self.assertTrue(nav.show_library)
            nav.cancel()
            nav.wait('library',30)
            nav.visible.return_value='ready'
            retry.return_value=False
            self.assertFalse(nav.library_failed(32))
            self.assertFalse(nav.show_library)
            self.assertFalse(nav.library_failed(32.8))
            self.assertTrue(nav.show_library)
            nav.select.assert_not_called()

    def test_resumed_website_can_refresh_a_prompt_without_a_panel_handoff(self):
        seat=Seat(None,'library')
        seat.direct=True
        seat.configure(['bwrap','--','chrome',app['LIBRARY_URL']],self.root)
        nav=seat.nav=app['DirectNavigation'](None,None)
        nav.visible=Mock(return_value='prompt')
        key=Mock(return_value=True)
        self.assertTrue(seat.navigate('library',key))
        self.assertGreater(nav.library_until,0)
        self.assertTrue(seat.navigate('resume',key))
        self.assertFalse(nav.library_until)
        self.assertTrue(seat.navigate('library',key,reload=True))
        self.assertFalse(nav.library_until)
        self.assertIsNone(nav.pending)
        self.assertEqual(key.call_count,2)

    def test_failed_library_keeps_same_kiosk_and_resume_does_not_reload(self):
        with self.assertRaisesRegex(ValueError, '网页已关闭'):
            self.call('music.browse',{'page':'resume'})
        self.spawn.assert_not_called()
        peer=self.channels()
        seat=Seat(peer,'library')
        seat.direct=True
        seat.nav=app['DirectNavigation'](None,None)
        key=Mock(side_effect=AssertionError('unexpected page load'))
        first=self.launch('library')
        # A known error can be returned before Chrome asks for the screen.
        with patch.dict(scope,discard_contacts=Mock()):
            worker=self.executor.submit(seat.background,None,None,[],key,library_error=True)
            result=first.result(timeout=3)
            self.assertTrue(result['active'] and result['libraryError'])
            self.assertTrue(self.call('music.status',{})['libraryError'])
            with music.DISPLAY.open('a+b') as lock:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            second=self.launch('resume')
            self.assertTrue(worker.result(timeout=3))
            peer.send(b'B'+seat.report(None,None))
            self.assertNotIn('libraryError',second.result(timeout=3))
            key.assert_not_called()
        self.spawn.assert_called_once_with('library')
        self.call('music.control',{'action':'stop'})

    def test_background_library_cancel_and_error_never_claim_display(self):
        peer=self.channels()
        start=self.launch()
        self.authorize(peer)
        peer.send(b'front')
        snapshot=Seat(None,'search').report(None,None)
        peer.send(b'B'+snapshot)
        start.result(timeout=3)
        with music.DISPLAY.open('a+b') as busy:
            fcntl.flock(busy,fcntl.LOCK_EX|fcntl.LOCK_NB)
            for packet in (b'cancelled',b'L'+snapshot):
                check=self.launch('library')
                self.assertEqual(peer.recv(32),b'plibrary')
                if packet==b'cancelled':
                    self.call('music.cancel',{})
                    self.assertEqual(peer.recv(32),b'cancel')
                peer.send(packet)
                self.assertEqual(check.result(timeout=3).get('libraryError',False),packet!=b'cancelled')
        self.call('music.control',{'action':'stop'})

    def test_library_flag_must_be_scoped_to_the_requested_page(self):
        peer=self.channels()
        first=self.launch('home')
        self.authorize(peer)
        peer.send(b'front')
        peer.send(b'L'+Seat(None,'home').report(None,None))
        with self.assertRaisesRegex(ValueError,'音乐连接已断开'):
            first.result(timeout=3)
        self.assertFalse(self.call('music.status',{})['active'])

    def test_kiosk_toolbar_returns_to_tauri_even_without_mpris(self):
        peer = self.channels()
        seat = Seat(peer, 'search')
        start = self.launch()
        self.authorize(peer)
        reader, writer = os.pipe()
        scan = Mock()
        renderer = Mock(return_value=scan)
        panel = Mock(side_effect=AssertionError('legacy player must not be entered'))
        xlib = {'Xlib':Mock(),'Xlib.ext':Mock(),'Xlib.ext.xtest':Mock()}
        with os.fdopen(reader,'rb',0) as touch, os.fdopen(writer,'wb',0) as output, \
                patch.dict(sys.modules,xlib), patch.dict(scope, Scanout=renderer, now_playing=panel,
                    toolbar=Mock(), online=Mock(return_value=True)), patch.object(Path,'read_text',return_value=''):
            for event in ((3,0,280),(3,1,32),(1,330,1),(0,0,0),(1,330,0),(0,0,0)):
                output.write(app['EVENT'].pack(0,0,*event))
            worker = self.executor.submit(app['browse'], None,None,touch,None,[Mock()],[],0,None,
                                          '播放面板',True,None,None,None,seat)
            try:
                self.assertEqual(start.result(timeout=2)['status'],'Stopped')
                self.assertFalse(worker.done())
                self.call('music.control', {'action':'stop'})
                self.assertEqual(worker.result(timeout=2),0)
                panel.assert_not_called()
            finally:
                if not worker.done():self.spawn.return_value[0].send(b'x')
                else:worker.result()

    def test_close_cancels_front_and_startup_failure_is_localized(self):
        peer = self.channels()
        self.proc.wait.return_value = 11
        failed = self.launch('listen')
        peer.send(b'')
        with self.assertRaisesRegex(ValueError,'网络已断开'):
            failed.result(timeout=3)
        peer = self.channels()
        ready = threading.Event()
        def spawn(page):
            ready.set()
            return self.spawn.return_value
        self.spawn.side_effect = spawn
        launch = self.launch('home')
        self.assertTrue(ready.wait(1))
        self.authorize(peer)
        peer.send(b'front')
        closing = self.executor.submit(self.service.close)
        self.assertEqual(peer.recv(128),b'cancel')
        peer.send(b'B'+Seat(peer,'home').report(None,None))
        launch.result(timeout=3)
        closing.result(timeout=3)
        self.assertIsNone(self.service.poll())
        self.proc.wait.assert_called_once()
        self.proc.send_signal.assert_not_called()

    def test_discard_touches_from_the_previous_owner(self):
        peer = self.channels()
        sensor = app['Touch'](0)
        sensor.channel = peer
        sensor.desktop_loading = True
        reader, writer = os.pipe()
        with os.fdopen(reader,'rb',0) as touch, os.fdopen(writer,'wb',0) as output:
            for event in ((3,0,753),(3,1,498),(1,330,1),(0,0,0),(1,330,0),(0,0,0)):
                output.write(app['EVENT'].pack(0,0,*event))
            self.assertFalse(app['loading_back'](touch,sensor))
            parent=self.spawn.return_value[0]
            parent.send(b'paint')
            self.assertTrue(Seat(peer,'home').take_display(touch))
            self.assertEqual(parent.recv(64),b'ready')
            self.assertFalse(app['select'].select([touch],[],[],0)[0])

    def test_private_stream_levels(self):
        fake = [{'client':None,'index':2}, {'client':3,'index':7,'volume':{'mono':{'value':32768}}}]
        with patch('subprocess.run', return_value=Mock(stdout=json.dumps(fake))) as command:
            self.assertEqual(app['stream_volume'](),50)
            self.assertEqual(command.call_count,1)
            self.assertEqual(app['stream_volume'](absolute=0),0)
            self.assertEqual(command.call_args.args[0], ['pactl','set-sink-input-volume','7','0%'])
            self.assertEqual(command.call_count,3)


if __name__ == '__main__':
    unittest.main()
