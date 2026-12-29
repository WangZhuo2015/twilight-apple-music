"""Check the actual X server's socket directory lifecycle in private temporary storage."""
import contextlib
import os
from pathlib import Path
import pwd
import runpy
import socket
import stat
import sys
import tempfile


def main(app):
    assert os.getuid()==0 and __debug__
    user=pwd.getpwnam('music')
    prepare=app['prepare_x11']
    with tempfile.TemporaryDirectory(dir='/tmp',prefix='x08-uid-') as temp:
        parent=Path(temp)
        parent.chmod(0o1777)
        folder=parent/'.X11-unix'
        def ready():
            prepare(user,folder)
            info=folder.lstat()
            assert stat.S_ISDIR(info.st_mode) and info.st_uid==0
            assert stat.S_IMODE(info.st_mode)==0o1777
        def refuse():
            try:prepare(user,folder)
            except OSError:return
            raise AssertionError('unsafe directory accepted')
        def legacy():
            folder.mkdir()
            os.chown(folder,user.pw_uid,user.pw_gid)
            folder.chmod(0o1777)
        # Fresh /tmp, including boot's restrictive umask.
        mask=os.umask(0o077)
        try:ready()
        finally:os.umask(mask)
        first=folder.stat().st_ino
        with contextlib.closing(socket.socket(socket.AF_UNIX)) as x:
            x.bind(str(folder/'X97'))
            ready()
            assert folder.stat().st_ino==first and (folder/'X97').is_socket()
        (folder/'X97').unlink()
        folder.rmdir()
        legacy()
        ready()
        folder.rmdir()
        legacy()
        with contextlib.closing(socket.socket(socket.AF_UNIX)) as x:
            x.bind(str(folder/'X97'))
            refuse()
            assert (folder/'X97').is_socket() and folder.stat().st_uid==user.pw_uid
        (folder/'X97').unlink()
        folder.chmod(0o700)
        refuse()
        os.chown(folder,user.pw_uid+1,user.pw_gid)
        folder.chmod(0o1777)
        refuse()
        assert folder.stat().st_uid==user.pw_uid+1
        folder.rmdir()
        other=parent/'other'
        other.mkdir(mode=0o700)
        folder.symlink_to(other)
        refuse()
        assert stat.S_IMODE(other.stat().st_mode)==0o700
        folder.unlink()
        folder.write_bytes(b'test')
        refuse()
        assert folder.read_bytes()==b'test'
        folder.unlink()
        parent.chmod(0o777)
        refuse()
        assert not folder.exists()
        parent.chmod(0o700)
    print('PASS clean boot, live root X97, empty music-owned directory, occupied directory, '
          'wrong mode, wrong owner, symlink, file and unsafe parent')


if __name__=='__main__':
    main(runpy.run_path(sys.argv[1] if len(sys.argv)>1 else '/x08/apps/apple-music'))
