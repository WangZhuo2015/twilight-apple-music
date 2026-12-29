"""Slint host transport for the optional, unprivileged Rust catalog process."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import select
import stat
import subprocess
import threading

READS = frozenset(('songs','albums','artists','playlists','recent','history',
                   'charts','mine','find','findAlbums','findLists','children','thumbs'))
LIMIT = 512 * 1024


def profile_scope(profile):
    # Stat only. Never open the browser's settings, cookies or credentials.
    try:
        directory = profile.lstat()
        if not stat.S_ISDIR(directory.st_mode) or stat.S_IMODE(directory.st_mode) != 0o700:
            return ''
        prefs = (profile/'Default'/'Preferences').lstat()
        if not stat.S_ISREG(prefs.st_mode) or prefs.st_uid != directory.st_uid:
            return ''
        return hashlib.sha256(str((directory.st_dev,directory.st_ino,directory.st_uid,
                                   prefs.st_ino,prefs.st_mtime_ns)).encode()).hexdigest()
    except OSError:
        return ''


def credentials(path):
    if not path:
        return None
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as source:
        info = os.fstat(source.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077 or info.st_size > 40000):
            raise ValueError('invalid API configuration permissions')
        try:
            config = json.load(source)
        except (ValueError,UnicodeError):
            raise ValueError('invalid API configuration') from None
        if not isinstance(config,dict) or set(config)-{'developerToken','musicUserToken','storefront'}:
            raise ValueError('invalid API configuration')
        return config


class Catalog:
    def __init__(self,executable,scope,config=None,db=':memory:',**identity):
        self.lock = threading.Lock()
        self.scope = scope
        self.direct = config is not None
        self.closed = False
        self.epoch = 0
        self.child = subprocess.Popen([str(executable),str(db)],stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env={'LANG':'C'},cwd='/',
            umask=0o077,**identity)
        try:
            if self.request(None,scope=scope(),config=config).get('code')!='ok':
                raise RuntimeError('catalog initialization failed')
        except BaseException:
            self.shutdown()
            raise

    def request(self,music,**data):
        epoch = self.epoch
        while True:
            with self.lock:
                if self.closed:
                    raise ValueError('closed')
                if epoch!=self.epoch:
                    return {'code':'cancelled'}
                result = self.exchange(data)
                if data.get('op')=='clear' or result.get('code') in ('login','denied','subscription'):
                    self.epoch+=1
            if 'web' in result:
                images=music.call('music.collection',dict(kind='thumbs',refs=result['web']))
                if images.get('code')!='ok':
                    return images
                data['covers']=images.get('covers',{})
            elif 'ask' in result:
                query=result['ask']
                if not music or query.get('kind') not in READS:
                    raise ValueError('unexpected operation')
                try:
                    answer=music.call('music.collection',query)
                except (ValueError,OSError):
                    answer={'code':'network'}
                data['reply']=dict(query=query,result=answer)
            else:
                return result

    def exchange(self,data):
        packet=json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()+b'\n'
        if len(packet)>LIMIT:
            raise ValueError('oversized catalog message')
        self.child.stdin.write(packet)
        self.child.stdin.flush()
        if not select.select([self.child.stdout],[],[],16)[0]:
            self.child.kill()
            raise TimeoutError()
        line = self.child.stdout.readline(LIMIT)
        if not line.endswith(b'\n'):
            raise OSError('catalog unavailable')
        return json.loads(line)

    def shutdown(self):
        self.closed = True
        if self.child.poll() is None:
            self.child.kill()
        self.child.wait()
        self.child.stdin.close()
        self.child.stdout.close()

    def close(self):
        # A worker waiting for the player must never block foreground exit.
        if self.closed:
            return
        if self.lock.acquire(blocking=False):
            try:
                self.closed = True
                with contextlib.suppress(OSError,ValueError):
                    msg = dict(op='close',scope=self.scope())
                    self.child.stdin.write(json.dumps(msg).encode()+b'\n')
                    self.child.stdin.flush()
                    self.child.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
            finally:
                self.lock.release()
        self.shutdown()


def start(binary,config_file,cache_dir):
    import pwd
    candidate = binary.with_name('twilight-data')
    info = candidate.lstat()
    if (info.st_uid!=0 or info.st_mode & 0o022 or not stat.S_ISREG(info.st_mode)
            or not os.access(candidate,os.X_OK)):
        raise PermissionError('untrusted catalog executable')
    user = pwd.getpwnam('music')
    config = credentials(config_file)
    profile = Path(user.pw_dir)/'official'/'profile'
    db = ':memory:'
    # Only the browser-backed mode uses the RAM preview across launches.
    if not config:
        try:
            cache_dir.mkdir(mode=0o700)
            os.chown(cache_dir,user.pw_uid,user.pw_gid)
        except FileExistsError:
            pass
        info = cache_dir.lstat()
        if (info.st_uid!=user.pw_uid or not stat.S_ISDIR(info.st_mode)
                or stat.S_IMODE(info.st_mode)!=0o700):
            raise PermissionError('unsafe cache directory')
        db = cache_dir/'pages.sqlite'
        if db.is_symlink():
            raise PermissionError('unsafe cache file')
    return Catalog(candidate,lambda:profile_scope(profile),config,db,
                   user=user.pw_uid,group=user.pw_gid,extra_groups=[])
