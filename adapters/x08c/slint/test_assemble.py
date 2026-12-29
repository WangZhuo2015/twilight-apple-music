"""Offline check of the standard package and its dependency boundary."""
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parent))
from assemble import assemble


class Package(unittest.TestCase):
    def setUp(self):
        workspace=tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.folder=Path(workspace.name)
        self.out=self.folder/'client.tar.gz'
        self.elf=self.folder/'fixture'
        header=bytearray(64)
        header[:6]=b'\x7fELF\x02\x01'
        header[16:20]=b'\x03\x00\xb7\x00'
        self.elf.write_bytes(header)

    def test_standard_package(self):
        (self.folder/'device.musickit.json').write_text('private')
        (self.folder/'signing.p8').write_text('private')
        assemble(self.out,self.elf,self.elf)
        with tarfile.open(self.out) as package:
            self.assertEqual(set(package.getnames()),{'twilight-music/'+name for name in (
                'launch.py','session.py','catalog_pipe.py','slint_service.py','slint-kiosk',
                'apple_catalog.py','apple_catalog.js','twilight-data','twilight-music',
                'icons-license.txt','LICENSE')})
            for member in package:
                self.assertTrue(member.isfile())
                self.assertEqual((member.uid,member.gid,member.uname,member.gname),(0,0,'',''))
                self.assertEqual(member.mode&0o022,0)
                if member.name.endswith('.py'):
                    (self.folder/Path(member.name).name).write_bytes(package.extractfile(member).read())
        usage=subprocess.check_output([sys.executable,'-IB',str(self.folder/'launch.py'),'--help'])
        self.assertNotIn(b'--authorize-api',usage)
        self.assertFalse((self.folder/'music_grant.py').exists())
        duplicate=self.folder/'duplicate.tar.gz'
        assemble(duplicate,self.elf,self.elf)
        self.assertEqual(self.out.read_bytes(),duplicate.read_bytes())

    def test_refuse_wrong_platform(self):
        self.elf.write_bytes(b'not an arm64 ELF')
        with self.assertRaises(ValueError):
            assemble(self.out,self.elf,self.elf)
        self.assertFalse(self.out.exists())

    def test_never_replace_existing_archive(self):
        self.out.write_bytes(b'existing')
        with self.assertRaises(FileExistsError):
            assemble(self.out,self.elf,self.elf)
        self.assertEqual(self.out.read_bytes(),b'existing')


if __name__=='__main__':
    unittest.main()
