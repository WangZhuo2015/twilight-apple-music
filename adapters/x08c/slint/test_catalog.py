"""Offline checks for the real Rust pipe and a synthetic player session."""
from pathlib import Path
import contextlib
import os
import sys
import tempfile
import threading
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parent))
sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'apps'))
from catalog_pipe import Catalog, credentials, profile_scope
from session import Session
import apple_catalog

class Player:
    def __init__(self):
        self.calls=[]
        self.library=apple_catalog.Library()
        self.library.local_index=True
        self.requested=threading.Event()
        self.resume=threading.Event()

    def close(self):
        self.library.close()

    def call(self,op,args):
        assert op=='music.collection'
        self.calls.append(args)
        if args['kind']=='thumbs':
            self.requested.set()
            if not self.resume.wait(timeout=3):raise TimeoutError()
            return dict(code='ok',covers={})
        if args['kind']=='play':
            assert args['ref'] in self.library.refs
            return dict(code='ok')
        rows=[dict(type='library-songs',id='i.'+str(i),title='Song',available=True,
                   duration=197,hasCover=True) for i in range(3)]
        value=dict(code='ok',signed=True,region='us',rows=rows,more=12)
        return apple_catalog.safe_result(self.library._result(args,value,None))

class Checks(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        self.scope='A'
        self.player=Player()
        self.addCleanup(self.player.close)
        self.q=dict(kind='songs')

    def catalog(self):
        c=Catalog(os.environ['SLINT_TEST_DATA'],lambda:self.scope,db=self.root/'db')
        self.addCleanup(c.close)
        return c

    def read(self,c):
        result=c.request(self.player,op='list',query=self.q)
        self.assertEqual(result['code'],'ok')
        self.assertNotIn('identity',str(result))
        return result['origin']

    def test_seal_and_crash(self):
        with contextlib.closing(self.catalog()) as c:
            self.assertEqual(self.read(c),'player')
        self.assertNotIn(b'i.0',(self.root/'db').read_bytes())
        with contextlib.closing(self.catalog()) as c:
            self.assertEqual(self.read(c),'cache')
            self.assertEqual(len(self.player.calls),1)
        self.scope='B'
        with contextlib.closing(self.catalog()) as c:
            self.assertEqual(self.read(c),'player')
        self.catalog().shutdown()
        self.assertEqual(self.read(self.catalog()),'player')

    def test_session_play_revalidates_and_navigation_cancels(self):
        with contextlib.closing(self.catalog()) as c:
            self.read(c)
        s=Session(None,self.player,None,self.catalog())
        s.emit=lambda **data:None
        s.load(self.q,s.revision)
        self.assertEqual(s.page['origin'],'cache')
        self.assertEqual(len(self.player.calls),1)
        ref=s.page['rows'][0]['ref']
        old=self.player.call
        def navigate(op,args):
            s.revision+=1
            return old(op,args)
        self.player.call=navigate
        s.action('play',dict(ref=ref),s.page_id)
        self.assertEqual(self.player.calls[-1]['kind'],'songs')
        self.player.call=old
        s.action('play',dict(ref=ref),s.page_id)
        self.assertEqual(self.player.calls[-1]['kind'],'play')
        self.assertEqual(len(self.player.calls[-1]['following']),2)
        self.assertEqual(self.player.calls[-1]['source'],dict(kind='songs',offset=12))
        s.reset()
        self.assertEqual(self.read(s.data),'player')

    def test_artwork_does_not_hold_play_lock(self):
        c=self.catalog()
        self.read(c)
        def art():
            c.request(self.player,op='thumbs',refs=['1:0'])
        worker=threading.Thread(target=art)
        worker.start()
        try:
            self.assertTrue(self.player.requested.wait(timeout=1))
            self.assertFalse(c.lock.locked())
            self.assertEqual(c.request(self.player,op='select',ref='1:0')['code'],'ok')
        finally:
            self.player.resume.set()
            worker.join()

    def test_prime_binds_without_playback(self):
        with contextlib.closing(self.catalog()) as c:
            self.read(c)
        s=Session(None,self.player,None,self.catalog())
        events=[]
        s.emit=lambda **data:events.append(data)
        s.schedule=lambda lane,fn,*args:fn(*args)
        s.route('prime',0)
        self.assertEqual(s.page['origin'],'cache')
        self.assertIn(dict(priming=False),events)
        self.assertEqual([q['kind'] for q in self.player.calls],['songs','songs'])
        s.action('play',s.page['rows'][0],s.page_id)
        self.assertEqual([q['kind'] for q in self.player.calls],['songs','songs','play'])

    def test_inflight_refresh_yields_to_play_and_obeys_logout(self):
        c=self.catalog()
        self.read(c)
        old=self.player.call
        def refresh(op,query):
            self.assertFalse(c.lock.locked())
            self.assertEqual(c.request(self.player,op='select',ref='1:0')['code'],'ok')
            c.request(None,op='clear')
            return old(op,query)
        self.player.call=refresh
        self.assertEqual(c.request(self.player,op='list',query=dict(self.q,refresh=True))['code'],'cancelled')
        self.player.call=old
        self.assertEqual(self.read(c),'player')

    def test_private_file_and_profile(self):
        cfg=self.root/'settings'
        cfg.write_text('{"storefront":"us"}')
        cfg.chmod(0o644)
        with self.assertRaises(ValueError):credentials(cfg)
        cfg.chmod(0o600)
        self.assertEqual(credentials(cfg),dict(storefront='us'))
        self.assertFalse(profile_scope(self.root))
        (self.root/'Default').mkdir()
        prefs=self.root/'Default'/'Preferences'
        prefs.touch()
        key=profile_scope(self.root)
        self.assertTrue(key)
        os.utime(prefs,(1,1))
        self.assertNotEqual(key,profile_scope(self.root))

if __name__=='__main__':unittest.main()
