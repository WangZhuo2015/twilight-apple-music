"""Assemble the standalone Slint client from an explicit list of artifacts."""
import argparse
import gzip
from pathlib import Path
import tarfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
RELEASE = Path('target/aarch64-unknown-linux-musl/release')
PLAYER = ROOT/'slint'/RELEASE/'twilight-music'
CATALOG = ROOT/'data'/RELEASE/'twilight-data'


def arm64(binary):
    with binary.open('rb') as source:
        header = source.read(64)
    # ELF64, little endian, executable or PIE, EM_AARCH64.
    if (len(header) != 64 or header[:6] != b'\x7fELF\x02\x01' or
            int.from_bytes(header[16:18],'little') not in (2,3) or
            int.from_bytes(header[18:20],'little') != 183):
        raise ValueError(f'{binary.name} 需要 Linux ARM64 可执行文件')


def assemble(output, player=PLAYER, catalog=CATALOG):
    arm64(player)
    arm64(catalog)
    # Never walk the build or configuration directories. Only these files
    # belong on the speaker, even when assembling from a working installation.
    files = {
        'twilight-music': player,
        'twilight-data': catalog,
        'launch.py': HERE/'launch.py',
        'session.py': HERE/'session.py',
        'catalog_pipe.py': HERE/'catalog_pipe.py',
        'slint_service.py': HERE.parent/'twilight/service/music.py',
        'slint-kiosk': HERE.parent/'apps/apple-music',
        'apple_catalog.py': ROOT/'apps/apple_catalog.py',
        'apple_catalog.js': ROOT/'apps/apple_catalog.js',
        'LICENSE': ROOT/'LICENSE',
        'icons-license.txt': ROOT/'twilight/web/music/icons-license.txt',
    }
    with output.open('xb') as dest:
        try:
            with gzip.GzipFile(filename='', fileobj=dest, mode='wb', mtime=0) as stream:
                with tarfile.open(mode='w|', fileobj=stream) as archive:
                    for name, path in files.items():
                        info = tarfile.TarInfo('twilight-music/'+name)
                        info.size = path.stat().st_size
                        info.mode = 0o755 if name in ('twilight-music','twilight-data','slint-kiosk') else 0o644
                        with path.open('rb') as source:
                            archive.addfile(info, source)
            dest.flush()
        except BaseException:
            output.unlink(missing_ok=True)
            raise


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='组装 X08C 标准版，仅需已编译的 Slint 客户端和 Rust 目录服务')
    parser.add_argument('output', type=Path)
    parser.add_argument('--player', type=Path, default=PLAYER)
    parser.add_argument('--catalog', type=Path, default=CATALOG)
    args = parser.parse_args()
    try:
        assemble(args.output, args.player, args.catalog)
    except FileExistsError:
        parser.error('输出文件已存在，请换一个文件名')
    except (OSError,ValueError) as error:
        parser.error(str(error))
