#!/usr/bin/env python3
"""Fetch the three system volumes and resume the large stored ZIP members of Apple's 26C5035r IPSW in the local build cache."""
import argparse
import concurrent.futures
import hashlib
import http.client
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import zipfile
import zlib

import macos27_root as root
sys.path.insert(0, str(root.UNIXNU / 'scripts'))
from unixnu.cli import Context, parser
from unixnu.ipsw import RangeFile

URL = 'https://updates.cdn-apple.com/2026FallSeed/53df7654-4865-4259-8dae-30177b76f104/UniversalMac_27.3_26C5035r_Restore.ipsw'
APP = ('141-22106-021.dmg', 54525952, '797bb1e07e354e80e75d3be2658d8f586b343dbdc05cb93cb880e772ab0d23d1')
MEMBERS = {'SystemOS': ('141-22145-021.dmg.aea', 2483027968),
           'OS': ('141-22233-021.dmg.aea', 11408506880)}
BLOCK = 2 << 20
LOCAL = threading.local()


def range_bytes(first, count, total):
    """A short HTTPS body can be continued only after validating another exact 206 range."""
    root.require(0 <= first < total and 0 < count <= min(BLOCK, total - first), 'range bounds')
    url = urllib.parse.urlsplit(URL)
    last = first + count - 1
    buf = bytearray()
    for attempt in range(16):
        start = first + len(buf)
        if not getattr(LOCAL, 'client', None):
            LOCAL.client = http.client.HTTPSConnection(url.hostname, timeout=35)
        conn = LOCAL.client
        try:
            conn.request('GET', url.path, headers={'Range': f'bytes={start}-{last}', 'Accept-Encoding': 'identity'})
            with conn.getresponse() as reply:
                if reply.status in (408, 429, 500, 502, 503, 504):
                    raise OSError('HTTP ' + str(reply.status))
                root.require(reply.status == 206 and
                             reply.getheader('Content-Range') == f'bytes {start}-{last}/{total}' and
                             reply.getheader('Content-Encoding', 'identity') == 'identity' and
                             reply.getheader('Content-Length', str(last-start+1)) == str(last-start+1),
                             f'bad Apple range response {reply.status}')
                while len(buf) < count:
                    data = reply.read1(min(count - len(buf), 65536))
                    if not data:
                        raise OSError('short HTTPS range')
                    buf.extend(data)
                return bytes(buf)
        except (OSError, http.client.HTTPException):
            conn.close()
            LOCAL.client = None
            if attempt == 15:
                raise
            time.sleep(min(8, .5 * 2**attempt))


def validate(path, info):
    crc = 0
    digest = hashlib.sha256()
    with root.regular_input(path) as f:
        root.require(os.fstat(f.fileno()).st_size == info.file_size, 'invalid stored member size')
        while data := f.read(BLOCK):
            crc = zlib.crc32(data, crc)
            digest.update(data)
    root.require(crc == info.CRC, 'stored member differs from Apple ZIP directory')
    return digest.hexdigest()


def fetch_app(archive, cache):
    name, size, pin = APP
    entries = [i for i in archive.infolist() if i.filename == name]
    root.require(len(entries) == 1 and entries[0].file_size == size, 'unexpected App component')
    info = entries[0]
    path = cache / name
    if not os.path.lexists(path):
        with tempfile.TemporaryDirectory(dir=cache) as temp:
            work = Path(temp) / name
            with archive.open(info) as source, work.open('xb') as target:
                while data := source.read(BLOCK):
                    root.require(target.tell() + len(data) <= size, 'oversized App component')
                    target.write(data)
            root.require(validate(work, info) == pin, 'wrong App component SHA-256')
            work.rename(path)
    root.require(validate(path, info) == pin, 'changed App component')
    record = cache / (name + '.json')
    if not os.path.lexists(record):
        with record.open('x') as out:
            json.dump(dict(member=name, source='remote', size=size, sha256=pin,
                           component='Cryptex1,AppOS'), out)
    print(f'PASS Apple ZIP CRC and App OS SHA-256: {pin}', flush=True)


def fetch(archive, key, cache, jobs):
    name, count = MEMBERS[key]
    entries = [i for i in archive.infolist() if i.filename == name]
    root.require(len(entries) == 1, 'ambiguous ZIP member')
    info = entries[0]
    root.require(info.compress_type == zipfile.ZIP_STORED and info.file_size == info.compress_size == count,
                 'unexpected ZIP member')
    with archive.open(info):
        first = archive.fp.tell()
    root.require(0 < first < first + count <= archive.start_dir, 'invalid ZIP extent')
    path = cache / name
    if not path.exists():
        scratch = cache / (name + f'.ranges-{info.CRC:08x}')
        scratch.mkdir(exist_ok=True)
        root.directory(scratch)
        indices = list(range(0, count, BLOCK))

        def part(pos):
            return scratch / f'{pos:012d}.chunk'

        def download(pos):
            dst = part(pos)
            length = min(BLOCK, count-pos)
            if dst.exists():
                with root.regular_input(dst) as f:
                    root.require(os.fstat(f.fileno()).st_size == length, 'invalid cached fragment')
                return length
            data = range_bytes(first + pos, length, archive.fp.size)
            temp = dst.with_suffix(f'.{os.getpid()}.tmp')
            with temp.open('xb') as out:
                out.write(data)
            temp.rename(dst)
            return length

        start = report = time.monotonic()
        done = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
            tasks = [pool.submit(download, pos) for pos in indices]
            try:
                for future in concurrent.futures.as_completed(tasks):
                    done += future.result()
                    now = time.monotonic()
                    if now - report >= 20 or done == count:
                        print(f'{key}: {done >> 20}/{count >> 20} MiB ({100*done/count:.1f}%) {now-start:.0f}s', flush=True)
                        report = now
            except BaseException:
                for task in tasks:
                    task.cancel()
                raise
        assembled = scratch / f'{os.getpid()}.joined'
        with assembled.open('xb') as out:
            for pos in indices:
                with root.regular_input(part(pos)) as f:
                    out.write(f.read(BLOCK))
        digest = validate(assembled, info)
        assembled.rename(path)
        for pos in indices:
            part(pos).unlink()
    else:
        digest = validate(path, info)
    record = path.with_suffix('.aea.json')
    if not record.exists():
        with record.open('x') as f:
            json.dump(dict(member=name, source='remote', size=count, sha256=digest,
                           component='OS' if key == 'OS' else 'Cryptex1,SystemOS'), f)
    print(f'PASS Apple ZIP CRC and size for {key}: {digest}', flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--jobs', type=int, default=8, choices=range(1, 25))
    cli.add_argument('--volume', choices=['App', *MEMBERS])
    args = cli.parse_args()
    device = root.HERE.parents[1]
    ctx = Context(parser().parse_args(['build', 'kernel', '--os', 'macos-27', '-D', str(device),
                                       '--config', str(device / 'unixnu.gha.toml')]))
    root.require(ctx.board['ipsw']['url'] == URL, 'wrong OS source')
    cache = ctx.out_root / 'ipsw' / '26C5035r'
    cache.mkdir(exist_ok=True, parents=True)
    root.directory(cache)
    # Use a direct TLS connection for both the directory and the member data.
    urllib.request.install_opener(urllib.request.build_opener(urllib.request.ProxyHandler({})))
    with RangeFile(URL, block=256 << 10, retries=8) as stream, zipfile.ZipFile(stream) as archive:
        if args.volume in (None, 'App'):
            fetch_app(archive, cache)
        if args.volume == 'App':
            return
        for name in ([args.volume] if args.volume else MEMBERS):
            fetch(archive, name, cache, args.jobs)


if __name__ == '__main__':
    main()
