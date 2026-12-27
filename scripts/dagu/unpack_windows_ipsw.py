#!/usr/bin/env python3
"""Read Apple's 26C5035r components with the Windows release of ipsw. Never mount them."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

import macos27_root as root
from fetch_windows_ipsw import MEMBERS
from unixnu.userdata import disk_blocks, image_size

CACHE = root.HERE.parents[1] / 'out/ipsw/26C5035r'
IPSW_EXE = 'e810eec55aeec4ef1e4f350f10b6089fe790b1cda2311b99800c6e910c68ea10'
SIZES = {'OS': 14493417472, 'SystemOS': 2917138432, 'App': 54525952}


def file_hash(path):
    with root.regular_input(path) as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def extract(name, folder, tool=None):
    row = root.image['plan']()['inputs'][name]
    target = folder / row['filename']
    if target.exists():
        root.image['check_raw'](target, row)
        print(f'PASS preserved {name} raw image {row["sha256"]}')
        return
    size = SIZES[name]
    root.require(shutil.disk_usage(folder).free > 2*size + 512*root.MIB, 'not enough space')
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        work = Path(tmp)
        if name == 'App':
            dmg = CACHE / '141-22106-021.dmg'
            root.require(file_hash(dmg) == row['sha256'], 'wrong App component')
        else:
            root.require(tool and file_hash(tool) == IPSW_EXE, 'expected ipsw 3.1.763 Windows x64')
            filename, length = MEMBERS[name]
            archive = CACHE / filename
            with root.regular_input(CACHE / (filename + '.json')) as f:
                record = json.loads(f.read(4096))
            root.require(record['member'] == filename and record['size'] == length == archive.stat().st_size
                         and file_hash(archive) == record['sha256'], 'changed IPSW member')
            # Use only the published tool's normal archive reader and HTTPS defaults.
            # No keys, debug output or credentials are supplied or collected.
            print(f'Opening Apple {name} with ipsw', flush=True)
            cmd = [tool, 'fw', 'aea', archive, '--output', work, '--no-color']
            result = subprocess.run(cmd, cwd=work, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            root.require(not result.returncode, f'ipsw could not open {filename} (exit {result.returncode})')
            dmg = work / archive.stem
            root.image['host_path'](dmg)
        root.require(image_size(dmg) == size, 'unexpected raw disk size')
        partial = work / row['filename']
        with partial.open('xb') as f:
            for data in disk_blocks(dmg, size):
                root.require(f.tell() + len(data) <= size, 'unexpected UDIF data')
                f.write(data)
            root.require(f.tell() == size, 'truncated disk')
        root.image['check_raw'](partial, row)
        partial.rename(target)
    print(f'PASS {name}: {size} bytes, {row["sha256"]}, {row["volume_uuid"]}', flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--ipsw', type=Path, help='path to ipsw.exe 3.1.763 x64')
    p.add_argument('--volume', choices=list(SIZES))
    args = p.parse_args()
    if os.name != 'nt':
        p.error('use fetch-macos27-volumes.py on macOS')
    root.directory(CACHE)
    folder = CACHE / 'raw-volumes'
    folder.mkdir(exist_ok=True)
    root.directory(folder)
    for name in ([args.volume] if args.volume else ['App', 'SystemOS', 'OS']):
        extract(name, folder, args.ipsw.absolute() if args.ipsw else None)
    if not args.volume:
        report = root.image['plan']()
        root.image['check_inputs'](report, folder)
        print('PASS: all three raw images', folder)


if __name__ == '__main__':
    main()
