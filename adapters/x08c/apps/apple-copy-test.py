"""Test disjoint mapped-frame work and serial recovery without a browser or LCD."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import TestCase, main
from unittest.mock import patch
import os, runpy, threading, time

APP=runpy.run_path(str(Path(__file__).with_name('apple-music')))


class SplitScan(TestCase):
    def setUp(self):
        self.view=APP['Scanout'].__new__(APP['Scanout'])
        self.view.bands={}
        self.view.readinto=True
        self.view._worker=None
        self.blitted={}
        self.tids=set()
        self.patch=patch.object(os,'cpu_count',return_value=4)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def tearDown(self):
        if self.view._worker:self.view._worker.shutdown()

    def copy(self,buf,y,span,fresh):
        self.tids.add(threading.get_ident())
        self.assertNotIn(y,self.blitted)
        self.blitted[y]=(span,fresh)
        lo,hi=span or (0,32)
        buf[lo*1280*4]=y//32+1
        return hi-lo

    def test_partition_hidden_partial(self):
        self.assertEqual(self.view._mapped_scan(self.copy,None,None,0,736),736)
        self.assertEqual(len(self.tids),2)
        self.assertEqual(self.blitted,dict.fromkeys(range(0,736,32),(None,True)))
        for y,buf in self.view.bands.items():self.assertEqual(buf[0],y//32+1)
        self.blitted.clear()
        self.tids.clear()
        spans={64:(8,16)}
        self.assertEqual(self.view._mapped_scan(self.copy,{0,64,512},spans,0,416),40)
        self.assertEqual(self.blitted,{0:(None,False),64:((8,16),False)})
        self.assertEqual(len(self.tids),1)

    def test_join_on_failure(self):
        event=threading.Event()
        def fail(buf,y,span,fresh):
            if y==0:
                time.sleep(.025)
                event.set()
            if y==384:raise OSError('mapping unavailable')
            return 0
        with self.assertRaises(OSError):self.view._mapped_scan(fail,None,None,0,736)
        self.assertTrue(event.is_set())
        self.assertEqual(self.view.bands,{})

    def test_worker_error(self):
        def fail(buf,y,span,fresh):
            if y==64:raise ValueError('bad region')
            return 0
        with self.assertRaises(ValueError):self.view._mapped_scan(fail,None,None,0,736)
        self.assertEqual(self.view.bands,{})

    def test_no_thread_budget(self):
        with patch.object(ThreadPoolExecutor,'submit',side_effect=RuntimeError('no thread')):
            self.assertEqual(self.view._mapped_scan(self.copy,None,None,0,736),736)
        self.assertIs(self.view._worker,False)
        self.assertEqual(len(self.tids),1)
        self.assertEqual(len(self.view.bands),23)


if __name__=='__main__':main()
