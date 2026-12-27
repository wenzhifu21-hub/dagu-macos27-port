#!/usr/bin/env python3
"""Verify a completed host-side dagu root file without a Mac or a private key."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts/dagu'))
import macos27_root as root


def verify(path, public, expected_anchor, profile=None):
    """Trust only independent 26C5035r pins and a separately obtained anchor digest."""
    profile = root.image['plan']() if profile is None else profile
    require = root.require
    key = root.anchor(public, root.UNIXNU / 'kits/VerifiedRoot')
    require(hashlib.sha256(key).hexdigest() == expected_anchor, 'unexpected owner key')
    digest = hashlib.sha256()
    with root.regular_input(path) as src, tempfile.TemporaryDirectory() as tmp:
        header = src.read(4096)
        require(len(header) == 4096 and struct.unpack_from('<8sII', header) == (b'SHNGROOT', 2, 6),
                'expected signed SHNGROOT v2')
        full = src.seek(0, 2)
        require(0 < full <= 31 << 30, 'root image outside the dedicated partition layout')
        rows = []
        cursor = root.MIB
        for index in range(6):
            _, offset, size, _, _, sha, _ = root.ENTRY.unpack_from(header, 24 + 128*index)
            label = root.NAMES[index % 3]
            pin = profile['inputs'][label]
            require(offset == cursor and 0 < size <= full-offset, 'misplaced extent')
            if index < 3:
                require(size % 512 == 0 and sha.hex() == pin['sha256'], 'unexpected source disk ' + label)
            else:
                label += '.vroot'
                require(size == 544 + 32*((rows[index-3]['size']+4095)//4096) and size <= 160*root.MIB,
                        'policy length mismatch')
            rows.append(dict(name=label, offset=offset, size=size, sha256=sha.hex()))
            cursor += root.align(size)
        require(full == cursor and header == root.header(dict(extents=rows, image_bytes=full)),
                'root directory mismatch')
        pages = (16 << 30)//4096
        data_offset = (47 << 30) - 4096*(pages + (pages + 32767)//32768 + 1)
        require(full + 4*root.MIB <= data_offset, 'insufficient guard space before Data')

        def padding(end):
            length = end - src.tell()
            require(0 <= length <= root.MIB and src.read(length) == bytes(length), 'nonzero or short padding')
            digest.update(bytes(length))

        # Authenticate each policy before accepting any of its per-block hashes.
        src.seek(4096)
        digest.update(header)
        for i, row in enumerate(rows):
            padding(row['offset'])
            if i < 3:
                policy = rows[i+3]
                src.seek(policy['offset'])
                envelope = src.read(policy['size'])
                require(hashlib.sha256(envelope).hexdigest() == policy['sha256'], 'corrupt policy')
                pin = dict(profile['inputs'][row['name']], bytes=row['size'])
                root.validate_envelope(envelope, public, key, pin, Path(tmp))
                src.seek(row['offset'])
                at = 544
            remaining = row['size']
            element = hashlib.sha256()
            while remaining:
                target = min(8*root.MIB, remaining)
                data = src.read(target)
                require(len(data) == target, 'truncated extent')
                element.update(data)
                digest.update(data)
                if i < 3:
                    for j in range(0, target, 4096):
                        require(hashlib.sha256(data[j:j+4096]).digest() == envelope[at:at+32],
                                'invalid signed block on ' + row['name'])
                        at += 32
                remaining -= target
            require(element.hexdigest() == row['sha256'], 'corrupt extent ' + row['name'])
            if i < 3:
                del envelope
        padding(full)
        require(not src.read(1), 'file changed size')
    return dict(sha256=digest.hexdigest(), image_bytes=full, extents=rows, hardware_tested=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('--public', required=True, type=Path, help='owner-public.pem')
    parser.add_argument('--anchor-sha256', required=True, help='independent kernel owner anchor SHA-256')
    args = parser.parse_args()
    try:
        print(json.dumps(verify(args.image, args.public, args.anchor_sha256), indent=2))
    except (OSError, ValueError, subprocess.CalledProcessError) as e:
        raise SystemExit(f'root verification failed: {e}')
