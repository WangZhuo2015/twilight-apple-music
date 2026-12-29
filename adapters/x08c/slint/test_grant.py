"""Local consent protocol only, with no Apple account or remote request."""
from pathlib import Path
import http.client
import json
import os
import sys
import tempfile
import threading
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parent))
import music_grant as grant


class Checks(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/'config.json'
        self.before=dict(developerToken='test.developer.only',storefront='us')
        grant.save(self.path,self.before)
        self.checks=[]
        def verify(dev,user):
            self.checks.append((dev,user))
            if user!='test-consent':raise ValueError()
            return 'jp'
        self.app=grant.Consent(self.path,verify=verify,port=0)
        worker=threading.Thread(target=self.app.serve_forever,args=(.02,),daemon=True)
        worker.start()
        self.addCleanup(self.app.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(self.app.shutdown)

    def request(self,path,value=None,extra=None):
        conn=http.client.HTTPConnection(grant.HOST,self.app.server_port,timeout=3)
        try:
            headers={'Content-Type':'application/json','Origin':self.app.origin,'X-Grant':self.app.nonce}
            headers.update(extra or {})
            conn.request('GET' if value is None else 'POST',path,
                         None if value is None else json.dumps(value),headers)
            r=conn.getresponse()
            self.assertEqual(r.getheader('Cache-Control'),'no-store')
            return r.status,r.read()
        finally:
            conn.close()

    def test_local_page(self):
        status,body=self.request('/')
        self.assertEqual(status,200)
        self.assertNotIn(self.before['developerToken'].encode(),body)
        self.assertNotIn(self.app.nonce.encode(),body)
        self.assertIn(b'kit.authorize()',body)
        self.assertNotIn(b'<input',body)
        self.assertEqual(self.request('/start',{})[0],200)

    def test_reject_other_origins_and_replays(self):
        for extra in ({'Origin':'https://invalid.example'},{'Host':'invalid.example'},
                      {'X-Grant':'wrong'},{'Content-Type':'text/plain'}):
            self.assertEqual(self.request('/finish',dict(musicUserToken='test-consent'),extra)[0],403)
        self.assertFalse(self.checks)
        self.assertEqual(self.request('/finish',dict(musicUserToken='test-consent'))[0],200)
        self.assertEqual(self.request('/finish',dict(musicUserToken='test-consent'))[0],403)
        self.assertEqual(grant.credentials(self.path),dict(self.before,storefront='jp',musicUserToken='test-consent'))
        self.assertEqual(self.path.stat().st_mode&0o777,0o600)
        self.assertTrue(self.app.done.is_set())

    def test_unverified_never_overwrites(self):
        for value in ('invalid','break\nheader','',None,'x'*(grant.MAX+1)):
            self.assertEqual(self.request('/finish',dict(musicUserToken=value))[0],400)
            self.assertEqual(grant.credentials(self.path),self.before)
        self.assertFalse(self.app.done.is_set())

    def test_private_directory(self):
        self.path.parent.chmod(0o755)
        with self.assertRaises(ValueError):
            grant.Consent(self.path,port=0)


if __name__=='__main__':
    unittest.main()
