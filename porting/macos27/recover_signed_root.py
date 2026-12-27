#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Recover a dagu SHNGROOT v2 file from a pinned plaintext boot.img and three original disks.

Requires Python 3.11+, cryptography, OpenSSL 3 and the adjacent UniXNU checkout.
Supply the plaintext SHA-256 published by the trusted build. This command never
signs, loads a private key, mounts a volume, or runs code from the boot image.
The output directory must be new. It is published only after full readback.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import uuid

import windows_boot as boot

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts/dagu'))
import macos27_root as root
from macos27_fileset import Fileset

require = root.require
RECORD = 544
HEADER = struct.Struct('<8s4I2Q16s32s32s32sQ')


def checked_directory(path):
    win = PureWindowsPath(path)
    require(not win.drive or win.root and re.fullmatch('[a-zA-Z]:', win.drive), 'local directories only')
    absolute = Path(os.path.abspath(path))
    for ancestor in reversed(absolute.parents):
        root.image['host_path'](ancestor)
    return root.directory(absolute)


def credentials(kernel, kernel_sha256, report):
    """Read bounded kernel constants, check 26C5035r pins and verify all three signatures."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa

    path, _ = boot.file_info(kernel, 256 * root.MIB)
    image = Fileset(path)
    require(hashlib.sha256(image.blob).hexdigest() == kernel_sha256, 'staged kernel changed')
    symbols = image.symbols('com.apple.kernel')
    ranges = []

    def read(name, size):
        require(name in symbols, 'missing or ambiguous kernel symbol ' + name)
        offset = image.offset(symbols[name], size)
        require(all(offset + size <= a or offset >= b for a, b in ranges), 'overlapping root constants')
        ranges.append((offset, offset + size))
        return image.blob[offset:offset+size]

    require(tuple(report['inputs']) == root.NAMES, 'unexpected disk order')
    rows = report['inputs'].values()
    require(read('_dagu_root_sha256', 96) == b''.join(bytes.fromhex(r['sha256']) for r in rows),
            'kernel disk hashes differ from profile')
    require(read('_dagu_root_uuid', 48) == b''.join(uuid.UUID(r['volume_uuid']).bytes for r in rows),
            'kernel UUIDs differ from profile')
    key = read('_verified_root_key', 395)
    require(key[:8] == b'VROOTKEY' and key[8] & 128 and key[391] & 1 and key[392:] == b'\1\0\1',
            'invalid VerifiedRoot public anchor')
    public = rsa.RSAPublicNumbers(65537, int.from_bytes(key[8:392], 'big')).public_key()
    pem = public.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    records = read('_dagu_root_signed_headers', 3 * RECORD)
    signed = {}
    for i, (name, row) in enumerate(report['inputs'].items()):
        record = records[i*RECORD:(i+1)*RECORD]
        try:
            public.verify(record[HEADER.size:], record[:HEADER.size], padding.PKCS1v15(), hashes.SHA256())
        except InvalidSignature as error:
            raise ValueError('invalid signed header for ' + name) from error
        fields = HEADER.unpack_from(record)
        size, table = fields[5], fields[9]
        require(0 < size <= 31 << 30 and size % 512 == 0 and
                fields == (b'VROOT01\0', 1, 160, 4096, 0, size, (size + 4095) // 4096,
                           uuid.UUID(row['volume_uuid']).bytes, bytes.fromhex(row['sha256']),
                           table, hashlib.sha256(key).digest(), 1), 'unexpected signed policy for ' + name)
        signed[name] = record
    return key, pem, signed


def recover_manifest(source, row, record, directory):
    """Preserve the original signed prefix and regenerate its ordered SHA-256 table."""
    size = row['bytes']
    require(len(record) == RECORD and HEADER.unpack_from(record)[5] == size, 'signed disk length mismatch')
    directory.mkdir()
    full, table = hashlib.sha256(), hashlib.sha256()
    with root.regular_input(source) as data, (directory / 'manifest.bin').open('xb') as output:
        output.write(record)
        left = size
        while left:
            target = min(left, 8 * root.MIB)
            chunk = memoryview(data.read(target))
            require(len(chunk) == target, 'truncated source disk')
            full.update(chunk)
            entries = b''.join(hashlib.sha256(chunk[i:i+4096]).digest() for i in range(0, target, 4096))
            table.update(entries)
            output.write(entries)
            left -= target
        require(not data.read(1) and full.hexdigest() == row['sha256'], 'source disk changed')
        require(table.digest() == HEADER.unpack_from(record)[9], 'signed hash table mismatch')


def recover(boot_path, boot_sha256, images, output):
    require(re.fullmatch('[0-9a-fA-F]{64}', boot_sha256), 'expected independent plaintext boot SHA-256')
    source = boot.read_file(boot_path, 192 * boot.MIB)
    actual = hashlib.sha256(source).hexdigest()
    require(actual == boot_sha256.lower(), 'plaintext boot SHA-256 mismatch')
    checked_directory(output.parent)
    output = root.new_local(output)
    raw = boot.decode(boot.ramdisk(source), dagu=True)
    firmware = source[:boot.PAGE + 8*boot.MIB]
    del source
    with tempfile.TemporaryDirectory(dir=output.parent, prefix='.dagu-recover-') as temporary:
        scratch = Path(temporary)
        payload = boot.check_fat(raw, scratch=scratch)
        del raw
        if 'dagu-usb-root=1' in payload['kernel_args'].split():
            from ram_firmware import check_boot
            check_boot(firmware)
        report = root.image['plan']()
        key, pem, signed = credentials(scratch / 'kernel.macho', payload['payload_kernel_sha256'], report)
        public = scratch / 'owner-public.pem'
        with public.open('xb') as file:
            file.write(pem)
        require(root.anchor(public, root.UNIXNU / 'kits/VerifiedRoot') == key, 'public anchor changed')
        images = checked_directory(images)
        for name, row in report['inputs'].items():
            _, info = boot.file_info(images / row['filename'], 31 << 30)
            require(info.st_size == HEADER.unpack_from(signed[name])[5], 'wrong source length for ' + name)
        root.image['check_inputs'](report, images)
        layout = root.checked_layout(report, scratch)
        extra = sum(part['size'] for part in layout['extents'][3:])
        require(shutil.disk_usage(scratch).free >= layout['image_bytes'] + extra + root.MIB,
                'insufficient space for root and temporary manifests')
        for name, row in report['inputs'].items():
            recover_manifest(images / row['filename'], row, signed[name], scratch / ('verified-root-' + name))
        stage = scratch / 'verified'
        stage.mkdir()
        layout = root.assemble(report, images, scratch, public, stage)
        # check_installation runs check_pair -> verify_root.verify independently of assemble.
        result = boot.check_installation(scratch, stage, payload['kernel_args'])
        require(result['root_sha256'] == layout['sha256'] and
                result['owner_anchor_sha256'] == hashlib.sha256(key).hexdigest(), 'pair readback changed')
        result.update(boot_sha256=actual, image_bytes=layout['image_bytes'], pair_checked=True,
                      public_readback_verified=True, macos_c_verifier_run=False,
                      device_access=False, hardware_tested=False, deployable=False)
        stage.rename(root.new_local(output))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--boot', required=True, type=Path, help='decrypted dagu Android v1 boot.img')
    parser.add_argument('--boot-sha256', required=True, help='plaintext SHA-256 from the trusted build log')
    parser.add_argument('--images', required=True, type=Path,
                        help='directory with OS.raw.dmg, SystemOS.raw.dmg and App.raw.dmg')
    parser.add_argument('--output', required=True, type=Path, help='new directory for verified output')
    args = parser.parse_args()
    try:
        result = recover(args.boot, args.boot_sha256, args.images, args.output)
    except (OSError, ValueError, KeyError, IndexError, TypeError, ImportError, struct.error,
            subprocess.CalledProcessError, root.image['disk'].BuildError) as error:
        parser.exit(1, f'FAIL: {error}\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
