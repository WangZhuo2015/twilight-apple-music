"""Device-only mono routing check. All samples stay on private null sinks."""
import os,pwd,sys,tempfile,subprocess,time,json,runpy,struct,collections,threading
from pathlib import Path
app=runpy.run_path(str(Path(__file__).resolve().with_name('apple-music')))
def play(run):
    server='unix:'+str(run/'audio')
    os.environ.update(HOME=str(run),XDG_RUNTIME_DIR=str(run),PULSE_SERVER=server)
    pulse=subprocess.Popen(app['pulse_command'](run,virtual=True),stderr=subprocess.DEVNULL)
    try:
        for i in range(80):
            if (run/'audio').is_socket():break
            assert pulse.poll() is None
            time.sleep(.05)
        def ctl(*args):
            return subprocess.check_output(['pactl',*args],timeout=3).decode().strip()
        assert app['select_speaker']()
        assert ctl('get-default-sink')=='x08_mono'
        opts=['--raw','--channels=2','--format=s16le','--rate=48000','--latency-msec=60']
        with tempfile.TemporaryFile(dir=run) as capture:
            with subprocess.Popen(['parec','--device=x08_pcm.monitor',*opts],stdout=capture) as rec:
                try:
                    time.sleep(.3)
                    packet=bytearray()
                    for l,r in ((8192,0),(0,12288),(8192,8192),(4096,-4096)):
                        packet.extend(struct.pack('<hhhh',l,r,-l,-r)*12000)
                    with subprocess.Popen(['pacat','--playback',*opts],stdin=subprocess.PIPE) as output:
                        t=threading.Thread(target=output.communicate,args=(packet,))
                        t.start()
                        time.sleep(.4)
                        def volumes():
                            return [(s['index'],s['sink'],s['client'],s['corked'],max(v['value'] for v in s['volume'].values()))
                              for s in json.loads(ctl('--format=json','list','sink-inputs'))]
                        print('streams',volumes(),flush=True)
                        t.join(8)
                        assert output.poll()==0
                    time.sleep(.45)
                finally:rec.terminate()
            capture.seek(0)
            samples=collections.Counter(struct.iter_unpack('<hh',capture.read()))
            print('levels',samples.most_common(12),flush=True)
            assert all(r==0 and abs(l) in (0,4096,6144,8192) for l,r in samples)
            for expected in (4096,6144,8192):
                assert sum(n for (l,r),n in samples.items() if abs(abs(l)-expected)<=1)>16000
    finally:
        pulse.terminate()
        pulse.wait(timeout=4)
if __name__=='__main__':
    u=pwd.getpwnam('music')
    assert u.pw_uid and u.pw_gid and not os.getuid()
    os.unshare(os.CLONE_NEWNET)
    os.setgroups([])
    os.setgid(u.pw_gid)
    os.setuid(u.pw_uid)
    os.environ.clear()
    os.environ.update(PATH='/usr/bin:/bin',USER='music',LOGNAME='music',LANG='C.UTF-8')
    os.chdir('/tmp')
    os.umask(0o077)
    with tempfile.TemporaryDirectory(dir='/tmp') as td:play(Path(td))
    print('PASS private mono route')
