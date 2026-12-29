"""Offline tests for boundaries and feature flags of the native music browser."""
import json
import os
import queue
import select
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import runpy
import unittest
from unittest.mock import Mock, patch

api = runpy.run_path(str(Path(__file__).resolve().parents[2]/'apps/apple_catalog.py'))
Library = api['Library']
req = api['request']


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.lib = Library()
        self.addCleanup(self.lib.close)

    def test_first_page_proves_ordered_recordings_but_not_browser_handles(self):
        def first(ids, **args):
            rows = [dict(id=s, title='A', type='library-songs', available=True) for s in ids]
            result = self.lib._result(dict(kind='songs',**args),
                                      dict(code='ok',signed=True,region='us',rows=rows,
                                           edition='a'*64),None)
            return api['safe_result'](result)
        one=first(['i.1','i.2'])
        self.assertNotEqual(one['edition'],'a'*64)
        self.lib.close()
        self.lib=Library()
        self.addCleanup(self.lib.close)
        two=first(['i.1','i.2'])
        self.assertEqual(one['edition'],two['edition'])
        self.assertNotEqual(one['rows'][0]['ref'],two['rows'][0]['ref'])
        self.assertNotEqual(two['edition'],first(['i.2','i.1'])['edition'])
        self.assertNotEqual(two['edition'],first(['i.1','i.3'])['edition'])
        self.assertNotIn('edition',first(['i.1','i.2'],offset=12))
        self.assertNotIn('edition',first(['i.1','bad id']))
        self.assertNotIn('edition',first([]))
        self.assertNotIn('edition',api['safe_result']({**one,'signed':False}))
        self.assertNotIn('edition',api['safe_result']({**one,'edition':'visible-id'}))

    def test_search_crosses_private_packet_boundary(self):
        args=dict(kind='find',term='测试🍂'*9000,offset=0)
        frames=list(api['packets'](42,args))
        self.assertGreater(len(frames),3)
        self.assertTrue(all(len(packet)<=16384 for packet in frames))
        for packet in frames[:-1]:
            self.lib.fragment(packet)
        self.assertEqual(json.loads(self.lib.parts[1]),[42,args])
        self.assertEqual(req(args),args)
        with self.assertRaises(ValueError):
            self.lib.submit(None,b'@'+(43).to_bytes(8,'big'))

    def test_request_is_closed(self):
        for raw in [None, [], {'kind':'find'}, {'kind':[]}, {'kind':'find','term':'x\n'},
                    {'kind':'play','ref':'p.123'},
                    {'kind':'play','ref':'a'*24,'offset':0}, {'kind':'songs','offset':True},
                    {'kind':'songs','offset':-2}, {'kind':'songs','offset':1000001},
                    {'kind':'play','item':{}}, {'kind':'songs','url':'https://invalid.invalid'},
                    {'kind':'list','code':'alert()'}, {'kind':'songs','restoring':True}]:
            with self.subTest(raw=raw),self.assertRaises(ValueError):
                req(raw)
        self.assertEqual(req({'kind':'mine','term':'夜曲'}), {'kind':'mine','term':'夜曲','offset':0})
        for kind in api['LISTS']:
            self.assertEqual(req({'kind':kind}), {'kind':kind,'offset':0})

    def test_visible_thumbnail_batch_never_accepts_urls_or_foreign_handles(self):
        ref='a'*24
        for refs in ([],[ref]*2,['bad'],[False],[{}],['https://invalid/'],[str(i)*24 for i in range(7)]):
            with self.assertRaises(ValueError):
                req(dict(kind='thumbs',refs=refs))
        self.assertEqual(req(dict(kind='songs',refresh=True)),dict(kind='songs',offset=0,refresh=True))
        with self.assertRaises(ValueError):
            req(dict(kind='songs',refresh=1))
        self.lib.function='bound'
        self.lib._answer=Mock()
        self.lib.submit(None,json.dumps([1,dict(kind='thumbs',refs=[ref])]))
        self.lib._answer.assert_called_once_with(None,1,{'code':'missing'})
        self.lib.refs[ref]=({'id':'1','type':'songs'}, {})
        jpeg='data:image/jpeg;base64,/9j/AQ=='
        self.lib._rpc=Mock(return_value=dict(result=dict(value=dict(code='ok',covers=[jpeg],url='private'))))
        self.lib.submit(None,json.dumps([2,dict(kind='thumbs',refs=[ref])]))
        self.lib.thumbs.join(1)
        self.assertEqual(self.lib.art[ref],jpeg)
        self.assertEqual(self.lib._answer.call_args.args[2],dict(code='ok',signed=False,covers={ref:jpeg}))

    def test_gallery_jpegs_fit_one_thumb_packet_but_never_ride_metadata(self):
        jpeg = 'data:image/jpeg;base64,/9j/'+'A'*14960
        refs = {str(i)*24:jpeg for i in range(6)}
        safe = api['safe_result']
        out = safe(dict(code='ok',covers=refs),'thumbs')
        self.assertEqual(out['covers'],refs)
        self.assertLess(len(json.dumps(out).encode()),api['MAX_PACKET']-1024)
        ref = next(iter(refs))
        bad = {ref:jpeg+'AAAA'}
        self.assertEqual(safe(dict(code='ok',covers=bad),'thumbs')['covers'],{})
        row = dict(type='albums',ref=ref,title='Album',cover=jpeg)
        self.assertNotIn('cover',safe(dict(code='ok',rows=[row]))['rows'][0])

    def test_refs_never_cross_process_lifetimes(self):
        track = {'id':'i.ab123','type':'library-songs','title':'A','catalogId':'3911',
                 'duration':184, 'available':True, 'internal':'sensitive'}
        self.lib._read = Mock(side_effect=[
            {'code':'ok','signed':True,'rows':[track.copy()],'more':12,'region':'us','url':'hidden'},
            {'code':'ok','signed':True,'preview':False}])
        reply = self.lib.run({'kind':'songs'})
        self.assertEqual(reply['region'],'us')
        self.assertEqual(reply['more'],12)
        for word in ('i.ab123','3911','sensitive','hidden'):
            self.assertNotIn(word,json.dumps(reply))
        row, = reply['rows']
        self.assertRegex(row['ref'],'^[0-9a-f]{24}$')
        self.assertEqual(row['type'],'songs')
        cmd = {'kind':'play','ref':row['ref']}
        played = self.lib.run(cmd)
        self.assertFalse(played['preview'])
        self.assertEqual(played['rows'],[row])
        self.assertEqual(self.lib._read.call_args.args[0]['item']['id'],track['id'])
        self.lib.close()
        self.assertEqual(self.lib.run(cmd),{'code':'missing'})

    def test_same_resource_and_fresh_session_handles(self):
        def page(_):
            return dict(code='ok', rows=[dict(id='1',type='songs',title='A',duration=179)])
        self.lib._read = page
        a = self.lib.run(dict(kind='charts'))['rows'][0]
        b = self.lib.run(dict(kind='find',term='A'))['rows'][0]
        self.assertEqual(a['ref'],b['ref'])
        other = Library()
        self.addCleanup(other.close)
        other._read = page
        self.assertNotEqual(a['ref'],other.run(dict(kind='charts'))['rows'][0]['ref'])

    def test_rejects_invalid_ids_and_covers(self):
        base = dict(id='1',ref='a'*24,title='A',type='songs',cover='https://invalid.invalid/a')
        self.lib._read = Mock(return_value={'code':'ok','rows':[
            dict(base,id='..'),dict(base,id='1/2'),dict(base,catalogId='?a'),dict(base,type='image'),
            dict(base,color='aabbcc',subtitle='x\n\u202e'),dict(base,id='2',cover='data:image/svg+xml;base64,FFFF'),
            dict(base,id='3',cover='data:image/jpeg;base64,/9j/AA==')]})
        a,b,c = self.lib.run({'kind':'songs'})['rows']
        self.assertNotEqual(a['ref'],base['ref'])
        self.assertEqual(a['subtitle'],'x')
        self.assertNotIn('cover',a)
        self.assertNotIn('cover',b)
        self.assertEqual(a['color'],'aabbcc')
        self.assertIn('cover',c)

    def test_queue_accepts_only_scoped_rows_and_limited_continuations(self):
        ref='a'*24
        play=dict(kind='play',ref=ref)
        source=dict(kind='children',ref=ref,offset=12)
        view=dict(kind='queue',generation=1)
        repeat=dict(kind='mode',generation=1,key='repeat',value=2)
        jump=dict(kind='jump',generation=1,slot=0,ref=ref)
        for valid in (view,repeat,jump,dict(view,offset=12),dict(play,following=[ref,ref],source=source),
                      dict(play,source=dict(kind='mine',term='夜',offset=12))):
            self.assertEqual(req(valid),valid)
        for bad in (dict(kind='queue'),dict(view,generation=False),dict(view,url='https://example.com'),
                    dict(view,offset=-1),dict(view,offset=True),dict(repeat,key='shuffle'),
                    dict(repeat,key='volume'),dict(repeat,value=False),dict(jump,slot=-1),
                    dict(jump,slot=True),dict(jump,ref='i.h'),dict(jump,offset=1),
                    dict(play,following=[ref]*13),dict(play,following=['https://example.com']),
                    dict(play,source=dict(source,offset=0)),dict(play,source=dict(source,refresh=True)),
                    dict(play,source=play),dict(play,source=dict(source,url='https://example.com'))):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                req(bad)

    def test_queue_does_not_reveal_ids_or_accept_another_song_generation(self):
        lib=self.lib
        lib.function='owned'
        lib._answer=Mock()
        view=dict(kind='queue',generation=33)
        current=dict(title='A',status='Playing',length=94)
        for gen,track in ((32,current),(33,None),(33,dict(current,status='Stopped'))):
            lib.submit(None,json.dumps([4,view]),track,gen)
            lib._answer.assert_called_with(None,4,{'code':'missing'})
        self.assertIsNone(lib.worker)
        first=dict(id='i.aa',type='library-songs',title='A',slot=0,available=True)
        second=dict(first,id='i.bb',title='B',slot=1)
        expected=dict(title='A',duration=94)
        lib._read=Mock(side_effect=[dict(code='ok',rows=[first,second,dict(second,slot=2)],
                           position=0,total=2,repeat=2,shuffle=3),dict(code='ok')])
        self.assertEqual(lib.run(view),{'code':'missing'})
        result=lib.run(view,expected)
        self.assertNotIn('shuffle',result)
        self.assertEqual([r['slot'] for r in result['rows']],[0,1])
        self.assertNotIn('i.bb',json.dumps(result))
        a,b=[row['ref'] for row in result['rows']]
        play=dict(kind='play',ref=a,following=[b,b])
        self.assertEqual(lib.run(dict(play,following=['e'*24])),{'code':'missing'})
        self.assertEqual(lib.run(dict(play,source=dict(kind='children',ref=a,offset=12))),{'code':'missing'})
        self.assertEqual(lib.run(play)['rows'][0]['ref'],a)
        self.assertEqual([r['id'] for r in lib._read.call_args.args[0]['following']],['i.bb','i.bb'])
        self.assertEqual(api['safe_result'](dict(result,position=2)),{'code':'missing'})

    def test_current_song_only_and_one_shot_detail_limits(self):
        for kind in ('artwork','lyrics'):
            request = dict(kind=kind,generation=2)
            self.assertEqual(req(request),request)
            for bad in [dict(kind=kind),dict(request,url='https://example.com'),
                        dict(request,ref='a'*24),dict(request,generation=True),
                        dict(request,generation=-1),dict(request,generation=2**53)]:
                with self.assertRaises(ValueError):
                    req(bad)
        base = dict(code='ok',signed=True,region='us')
        art = dict(base,album='Disc',tones=['ABCDEF','222233','AABBEE'],hasLyrics=True,
                   jacket='data:image/jpeg;base64,/9j/'+'a'*62000)
        safe = api['safe_result']
        self.assertEqual(safe(art),base)
        self.assertEqual(safe(dict(art,url='secret',lines=[],id=81),'artwork'),art)
        self.assertNotIn('retryJacket',safe(dict(art,retryJacket=True),'artwork'))
        self.assertNotIn('retryJacket',safe(dict(base,retryJacket='yes'),'artwork'))
        self.assertTrue(safe(dict(base,retryJacket=True),'artwork')['retryJacket'])
        for bad in ['https://example.com',art['jacket']*2,'data:image/svg+xml;base64,AAAA']:
            self.assertNotIn('jacket',safe(dict(art,jacket=bad),'artwork'))
        timed = dict(base,lines=[[0,'甲'],[1200,'乙'],[1200,'丙']])
        self.assertEqual(safe(dict(timed,ttml='secret',album='test'),'lyrics'),timed)
        self.assertEqual(safe(dict(base,lines=[[-1,'A']]),'lyrics')['lines'],[[-1,'A']])
        self.assertNotIn('lines',safe(timed))
        self.assertNotIn('lines',safe(dict(timed,signed=False),'lyrics'))
        for bad in [[[2,'a'],[0,'b']], [[-1,'a'],[5,'b']], [[True,'b']], [['1','b']],
                    [[0,'abc\n']], [[0,'甲'*500]]*100]:
            self.assertNotIn('lines',safe(dict(base,lines=bad),'lyrics'))

        for rows in ([[3,'x'*513]], [[0,'a']]*641):
            self.assertEqual(safe(dict(base,lines=rows,more=701),'lyrics'),dict(base,lines=rows,more=701))
        args = dict(kind='lyrics',generation=123,offset=701)
        self.assertEqual(api['request'](args),args)

    def test_preserves_rights_error_without_private_data(self):
        result = api['safe_result']({'signed':True,'region':'us','code':'subscription',
                    'detail':'secret','rows':[]})
        self.assertEqual(result,{'code':'subscription','signed':True,'region':'us'})
        self.assertEqual(api['safe_result']({'code':'anything else'}),{'code':'network'})

    def test_transport_reply_passes_slow_library_read_on_same_pipe(self):
        lib = self.lib
        receive, lib.tx = os.pipe()
        lib.rx, send = os.pipe()
        for fd in (receive,lib.tx,lib.rx,send):
            self.addCleanup(os.close,fd)
        lib.function = 'owned'
        current = dict(title='Piece', length=94, status='Playing')
        def read_call():
            return json.loads(os.read(receive,4096).rstrip(b'\0'))
        def reply(seq,result):
            return json.dumps(dict(id=seq,result=result)).encode()+b'\0'
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(lib._rpc, 'metadata', time.monotonic()+3)
            meta = read_call()
            second = pool.submit(lib.transport,'seek',.25,current)
            ctrl = read_call()
            self.assertEqual(ctrl['params']['arguments'][0]['value'],
                             dict(kind='transport',action='seek',value=.25,title='Piece',duration=94,playing=True))
            os.write(send,reply(99,{})+reply(ctrl['id'],{'result':{'value':{'code':'ok'}}}))
            self.assertIsNone(second.result(timeout=1))
            self.assertFalse(first.done())
            os.write(send,reply(meta['id'],{'ok':True}))
            self.assertEqual(first.result(timeout=1),{'ok':True})
        self.assertEqual(lib.waiting,{})
        with self.assertRaises(ValueError):
            req({'kind':'transport','action':'seek','value':.25})

    def test_play_passes_refresh_on_the_live_pipe_and_keeps_the_selected_card(self):
        lib = self.lib
        receive, lib.tx = os.pipe()
        lib.rx, send = os.pipe()
        for fd in (receive,lib.tx,lib.rx,send):
            self.addCleanup(os.close,fd)
        lib.session,lib.function = 'private','bound'
        card = dict(id='i.1',type='library-songs',title='A',available=True)
        with patch.object(lib,'_read',return_value=dict(code='ok',rows=[card.copy()])):
            shown = lib.run(dict(kind='songs'))['rows'][0]
        results = queue.Queue()
        lib._answer = lambda channel,seq,data: results.put((seq,data))
        def read_call():
            self.assertTrue(select.select([receive],[],[],1)[0])
            cmd = json.loads(os.read(receive,4096).rstrip(b'\0'))
            self.assertEqual(cmd['sessionId'],'private')
            self.assertEqual(cmd['method'],'Runtime.callFunctionOn')
            self.assertEqual(cmd['params']['objectId'],'bound')
            return cmd['id'],cmd['params']
        def reply(ident,**extra):
            response=dict(id=ident,result=dict(result=dict(value=dict(code='ok',**extra))))
            os.write(send,json.dumps(response).encode()+b'\0')
        lib.submit(None,json.dumps([10,dict(kind='songs',refresh=True)]))
        first,read=read_call()
        self.assertFalse(read['userGesture'])
        play=dict(kind='play',ref=shown['ref'],following=[shown['ref']]*2)
        lib.submit(None,json.dumps([11,play]))
        second,write=read_call()
        self.assertTrue(write['userGesture'])
        self.assertEqual([x['id'] for x in write['arguments'][0]['value']['following']],['i.1']*2)
        lib.submit(None,json.dumps([12,play]))
        self.assertEqual(results.get(timeout=1),(12,dict(code='limited')))
        reply(first,rows=[dict(card,title='B')])
        seq,refreshed=results.get(timeout=1)
        self.assertEqual((seq,refreshed['rows'][0]['title']),(10,'B'))
        reply(second)
        seq,verified=results.get(timeout=1)
        self.assertEqual((seq,verified['rows']),(11,[shown]))
        self.assertEqual(lib.waiting,{})

    def test_queue_is_bounded_and_does_not_wait_for_page_or_delay_play(self):
        lib=self.lib
        lib.function='bound'
        current=dict(title='A',status='Playing',length=95)
        ref='a'*24
        lib.refs[ref]=(dict(id='1',type='songs'),dict(ref=ref,title='A',type='songs'))
        results=queue.Queue()
        started={kind:threading.Event() for kind in ('songs','queue','play')}
        release={kind:threading.Event() for kind in started}
        for event in release.values():
            self.addCleanup(event.set)
        def dispatch(args):
            kind=args['kind']
            started[kind].set()
            release[kind].wait(3)
            return dict(code='ok')
        lib._read=dispatch
        lib._answer=lambda channel,seq,data: results.put((seq,data['code']))
        def submit(seq,kind,**fields):
            lib.submit(None,json.dumps([seq,dict(kind=kind,**fields)]),current,3)
        submit(1,'songs',offset=12)
        self.assertTrue(started['songs'].wait(1))
        submit(2,'queue',generation=3)
        self.assertTrue(started['queue'].wait(1))
        submit(3,'queue',generation=3)
        self.assertEqual(results.get(timeout=1),(3,'limited'))
        submit(4,'play',ref=ref)
        self.assertTrue(started['play'].wait(1))
        release['queue'].set()
        self.assertEqual(results.get(timeout=1),(2,'missing'))
        submit(5,'queue',generation=3)
        self.assertEqual(results.get(timeout=1),(5,'limited'))
        release['play'].set()
        self.assertEqual(results.get(timeout=1),(4,'ok'))
        release['songs'].set()
        self.assertEqual(results.get(timeout=1),(1,'ok'))

    def test_only_confirmed_playback_signals_the_seat_and_submission_validates_once(self):
        lib=self.lib
        ref='a'*24
        lib.refs[ref]=(dict(id='1',type='songs'),dict(ref=ref,title='A',type='songs'))
        lib._answer=Mock()
        lib._read=Mock(side_effect=[dict(code='playback'),dict(code='ok')])
        validate=Mock(wraps=req)
        with patch.dict(lib.submit.__globals__,request=validate):
            for seq,expected in enumerate(('playback','ok'),1):
                self.assertIs(lib.submit(None,json.dumps([seq,dict(kind='play',ref=ref)])),True)
                lib.writer.join(1)
                self.assertEqual(validate.call_count,seq)
                self.assertEqual(lib._answer.call_args.args[2]['code'],expected)
                self.assertEqual(bool(select.select([lib.activity],[],[],0)[0]),expected=='ok')
            self.assertEqual(os.read(lib.activity,4096),b'1')
            with self.assertRaises(ValueError):
                lib.submit(None,json.dumps([3,dict(kind='play',ref=ref,offset=0)]))
            self.assertEqual(lib._read.call_count,2)
            self.assertFalse(select.select([lib.activity],[],[],0)[0])

    def test_queue_read_cannot_delay_a_jump(self):
        lib=self.lib
        lib.function='bound'
        ref='a'*24
        lib.refs[ref]=(dict(id='1',type='songs'),dict(ref=ref,title='A',type='songs'))
        current=dict(title='A',status='Playing',length=95)
        started,release=threading.Event(),threading.Event()
        self.addCleanup(release.set)
        results=queue.Queue()
        def dispatch(args):
            if args['kind']=='queue':
                started.set()
                release.wait(3)
                return dict(code='ok',position=0,total=1,
                            rows=[dict(id='1',type='songs',title='stale',slot=0)])
            return dict(code='ok')
        lib._read=dispatch
        lib._answer=lambda channel,seq,data: results.put((seq,data['code']))
        lib.submit(None,json.dumps([1,dict(kind='queue',generation=3)]),current,3)
        self.assertTrue(started.wait(1))
        lib.submit(None,json.dumps([2,dict(kind='jump',generation=3,slot=0,ref=ref)]),current,3)
        self.assertEqual(results.get(timeout=1),(2,'ok'))
        release.set()
        self.assertEqual(results.get(timeout=1),(1,'missing'))
        self.assertEqual(len(lib.refs),1)
        self.assertEqual(lib.refs[ref][1]['title'],'A')

    def test_subscription_signal_only_crosses_boundary_as_an_authenticated_boolean(self):
        base = dict(signed=True, region='us', code='subscription')
        for active in [True,False]:
            safe = api['safe_result'](dict(base,subscriptionActive=active,meta={'private':True}))
            self.assertEqual(safe,dict(base,subscriptionActive=active))
            self.assertEqual(api['safe_result'](safe),safe)
        for patch in [dict(signed=False),dict(region=''),dict(code='ok'),dict(code='login'),
                      dict(subscriptionActive='true'),dict(subscriptionActive=0),dict(subscriptionActive=None)]:
            self.assertNotIn('subscriptionActive',api['safe_result']({**base,'subscriptionActive':False,**patch}))

    def test_audio_tab_owns_exactly_one_library_view(self):
        def page(url):
            return dict(type='page',url=url,targetId='audio')
        start=api['START']
        for tabs in ([],[page(start),page(start)],[page('https://music.apple.com/library/songs')],
                     [page(start),page('https://music.apple.com/')],
                     [page('https://music.apple.com/library/albums/extra')],
                     [page('https://example.org/library/albums')]):
            self.lib._rpc=Mock(return_value=dict(targetInfos=tabs))
            self.assertFalse(self.lib._attach(7))
            self.lib._rpc.assert_called_once_with('Target.getTargets',7)
        self.lib._rpc=Mock(side_effect=[dict(targetInfos=[page('https://music.apple.com/us/library/albums/')]),
                                      dict(sessionId='a'),dict(result=dict(type='function',objectId='b'))])
        self.assertTrue(self.lib._attach(7))
        self.assertEqual(self.lib.function,'b')

    def test_never_launches_debugger_with_login_or_custom_profiles(self):
        base = ['/usr/bin/bwrap','--user-data-dir=/home/music/profile',api['START']]
        for cmd in (base[:-1]+['https://music.apple.com/'], base[1:],
                    [base[0],'--user-data-dir=/other',base[2]],
                    *([base[0],arg,*base[1:]] for arg in ['--remote-debugging-port=1234','--no-sandbox','--proxy-server=x'])):
            with self.assertRaises(ValueError):
                self.lib.launch(cmd)


if __name__ == '__main__':
    unittest.main()
