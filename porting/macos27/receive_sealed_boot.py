#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Receive the local single-member ZIP produced by the dagu sealed boot CI job.

Supply all three independent build digests and the local recipient key file.
Requires Python 3.11+ and OpenSSL 3. No download, extraction, mounting or
device access. Decryption stays in memory until GCM and boot checks succeed.
"""
import argparse
import hashlib
import io
import json
import ntpath
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import struct
import subprocess
import tempfile
import zipfile
import zlib

import windows_boot as boot

require = boot.require
CERTIFICATE = Path(__file__).resolve().with_name('boot-recipient.pem')
CERTIFICATE_SHA256 = '3aef5b9470f65be135c3e852e77395d98e4b75fcb9c861efd1f5f9315a78f88b'
BOOT_LIMIT = 192 * boot.MIB
SEALED_LIMIT = BOOT_LIMIT + 65536
ZIP_LIMIT = SEALED_LIMIT + boot.MIB
MEMBER = 'boot.img.cms'


def check_digest(data, expected, label):
    require(hashlib.sha256(data).hexdigest() == expected.lower(), label + ' SHA-256 mismatch')


def single_file(path, limit):
    path, info = boot.file_info(path, limit)
    require(info.st_nlink == 1, 'input must not be linked')
    return path


def new_output(path):
    win = PureWindowsPath(path)
    require(not win.drive or win.root and re.fullmatch('[a-zA-Z]:', win.drive), 'local output only')
    for part in win.parts[bool(win.anchor):]:
        reserved = ntpath.isreserved(part) if hasattr(ntpath, 'isreserved') else PureWindowsPath(part).is_reserved()
        require(':' not in part and not reserved, 'device or alternate data stream')
    require(path.name not in ('', '.', '..'), 'expected a new file')
    dest = Path(os.path.abspath(path))
    require(dest.parts[1:2] not in (('dev',), ('proc',), ('sys',)), 'invalid output path')
    for parent in reversed(dest.parents):
        info = parent.lstat()
        require(stat.S_ISDIR(info.st_mode) and not getattr(info, 'st_reparse_tag', 0),
                'output parent must be a local directory without links')
    require(not os.path.lexists(dest), 'preserving existing output')
    return dest


def zip_member(data):
    """Accept the single ordinary file only, including ZIPs with a streaming data descriptor."""
    require(22 <= len(data) <= ZIP_LIMIT, 'invalid ZIP size')
    # Check the bounded central directory before zipfile allocates per-member objects.
    end = struct.unpack_from('<4s4H2IH', data, len(data)-22)
    _, _, _, _, _, length, offset, comment = end
    require(end[:5] == (b'PK\x05\x06', 0, 0, 1, 1) and comment == 0 and
            46 <= length <= 65536 and offset + length == len(data)-22, 'expected a single-file ZIP')
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        require(len(archive.infolist()) == 1, 'expected exactly one ZIP member')
        info = archive.infolist()[0]
        mode = info.external_attr >> 16
        require(info.header_offset == 0 and info.filename == info.orig_filename == MEMBER and
                stat.S_IFMT(mode) in (0, stat.S_IFREG) and not info.external_attr & 0x410 and
                not info.comment and not info.flag_bits & ~0x80e and
                info.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) and
                0 < info.compress_size <= ZIP_LIMIT and 0 < info.file_size <= SEALED_LIMIT,
                'expected only regular boot.img.cms')
        header = struct.unpack_from('<4s5H3I2H', data)
        name, extra = header[-2:]
        require(header[0] == b'PK\x03\x04' and header[2:4] == (info.flag_bits, info.compress_type)
                and data[30:30+name] == MEMBER.encode('ascii'), 'invalid local ZIP header')
        at = 30 + name + extra + info.compress_size
        values = (info.CRC, info.compress_size, info.file_size)
        if info.flag_bits & 8:
            require(offset-at in (12, 16) and data[at:offset-12] in (b'', b'PK\x07\x08') and
                    struct.unpack_from('<3I', data, offset-12) == values, 'invalid ZIP data descriptor')
        else:
            require(at == offset and header[6:9] == values, 'ZIP local fields mismatch')
        with archive.open(info) as stream:
            sealed = stream.read(SEALED_LIMIT + 1)
            require(len(sealed) == info.file_size and not stream.read(1), 'bad member length')
    return sealed


def der_parts(data, tags):
    """Read only the specified definite-length DER fields, without copying the ciphertext."""
    data = memoryview(data)
    result = []
    pos = 0
    for tag in tags:
        require(pos + 2 <= len(data) and data[pos] == tag, 'unexpected CMS field')
        length = data[pos + 1]
        pos += 2
        if length >= 128:
            width = length & 127
            require(1 <= width <= 4 and pos + width <= len(data) and data[pos], 'bad DER length')
            length = int.from_bytes(data[pos:pos+width], 'big')
            require(length >= 128, 'noncanonical DER length')
            pos += width
        require(pos + length <= len(data), 'truncated CMS')
        result.append(data[pos:pos+length])
        pos += length
    require(pos == len(data), 'unexpected extra CMS data')
    return result


def cms_size(sealed):
    """Enforce the OpenSSL CI recipe. OpenSSL performs all cryptographic operations."""
    outer, = der_parts(sealed, [0x30])
    kind, content = der_parts(outer, [6, 0xa0])
    require(kind == bytes.fromhex('2a864886f70d0109100117'), 'expected CMS AuthEnvelopedData')
    envelope, = der_parts(content, [0x30])
    version, recipients, encrypted, tag = der_parts(envelope, [2, 0x31, 0x30, 4])
    recipient, = der_parts(recipients, [0x30])
    key_version, _, algorithm, wrapped = der_parts(recipient, [2, 0x30, 0x30, 4])
    # RSAES-OAEP with both SHA-256 and MGF1(SHA-256), as encoded by OpenSSL 3.
    oaep = bytes.fromhex('06092a864886f70d010107302b'
                         'a00d300b0609608648016503040201'
                         'a11a301806092a864886f70d010108300b0609608648016503040201')
    require(version == key_version == b'\0' and algorithm == oaep and len(wrapped) == 384,
            'expected one RSA-3072 OAEP SHA-256 recipient')
    payload_type, cipher, ciphertext = der_parts(encrypted, [6, 0x30, 0x80])
    oid, parameters = der_parts(cipher, [6, 0x30])
    nonce, tag_size = der_parts(parameters, [4, 2])
    require(payload_type == bytes.fromhex('2a864886f70d010701') and
            oid == bytes.fromhex('60864801650304012e') and len(nonce) == 12 and
            tag_size == b'\x10' and len(tag) == 16, 'expected AES-256-GCM with 16-byte tag')
    size = len(ciphertext)
    require(boot.PAGE <= size <= BOOT_LIMIT and size % boot.PAGE == 0, 'invalid encrypted boot size')
    return size


def decrypt(sealed, key):
    expected_bytes = cms_size(sealed)
    cert = single_file(CERTIFICATE, 16384)
    check_digest(boot.read_file(cert, 16384), CERTIFICATE_SHA256, 'recipient certificate')
    key = single_file(key, 65536)
    openssl = shutil.which('openssl')
    require(openssl, 'OpenSSL 3 required on PATH')
    version = subprocess.run([openssl, 'version'], stdin=subprocess.DEVNULL, capture_output=True, check=True)
    require(version.stdout.startswith(b'OpenSSL 3.'), 'expected OpenSSL 3')
    # OpenSSL may emit bytes before authenticating the final tag. Never use -out,
    # display its diagnostics, or expose its output through a CalledProcessError.
    result = subprocess.run([openssl, 'cms', '-decrypt', '-binary', '-inform', 'DER',
                             '-recip', cert, '-inkey', key, '-passin', 'pass:'],
                            input=sealed, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    require(result.returncode == 0, 'CMS decryption or authentication failed')
    require(len(result.stdout) == expected_bytes, 'decrypted length mismatch')
    return result.stdout


def publish(dest, data, digest):
    """Stage authenticated bytes on the destination volume and never replace a file."""
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix='.dagu-receive-') as tmp:
        staged = Path(tmp) / 'boot.img'
        with staged.open('xb') as stream:
            require(stream.write(data) == len(data), 'short write')
        with staged.open('rb') as stream:
            require(hashlib.file_digest(stream, 'sha256').hexdigest() == digest.lower(), 'readback mismatch')
        if os.name == 'nt':
            staged.rename(dest)  # Windows rename fails if the destination appeared.
        else:
            os.link(staged, dest)  # POSIX rename would overwrite another process's output.


def receive(archive, archive_sha256, sealed_sha256, boot_sha256, key, output, *, trace_firmware=False):
    for expected in (archive_sha256, sealed_sha256, boot_sha256):
        require(re.fullmatch('[0-9a-fA-F]{64}', expected), 'provide three independent SHA-256 digests')
    dest = new_output(output)
    data = boot.read_file(single_file(archive, ZIP_LIMIT), ZIP_LIMIT)
    check_digest(data, archive_sha256, 'archive')
    sealed = zip_member(data)
    del data
    check_digest(sealed, sealed_sha256, 'boot.img.cms')
    plain = decrypt(sealed, key)
    del sealed
    check_digest(plain, boot_sha256, 'plaintext boot')
    if trace_firmware:
        from ram_firmware import check_boot
        from experiments.pair_trace_boot import _content_id
        check_boot(plain, require_trace=True)
        size, = struct.unpack_from('<I', plain, 8)
        require(len(plain) == boot.PAGE + size + (-size % boot.PAGE) and
                not any(plain[boot.PAGE+size:]) and not any(plain[16:32]) and
                plain[576:608] == _content_id(plain[boot.PAGE:boot.PAGE+size], b''),
                'expected a firmware-only trace boot.img')
    else:
        boot.ramdisk(plain)  # Android v1 layout, magic, addresses, padding and mkbootimg ID.
    publish(dest, plain, boot_sha256)
    return dict(boot_sha256=boot_sha256.lower(), boot_bytes=len(plain), sealed_sha256=sealed_sha256.lower(),
                archive_sha256=archive_sha256.lower(), recipient_sha256=CERTIFICATE_SHA256,
                gcm_verified=True, device_access=False, hardware_tested=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', required=True, type=Path, help='local encrypted artifact ZIP')
    parser.add_argument('--archive-sha256', required=True, help='artifact digest from the CI service')
    parser.add_argument('--sealed-sha256', required=True, help='boot.img.cms digest from the trusted build log')
    parser.add_argument('--boot-sha256', required=True, help='plaintext boot.img digest from the same build')
    parser.add_argument('--key', required=True, type=Path, help='local recipient private key file')
    parser.add_argument('--output', required=True, type=Path, help='new local boot.img file')
    parser.add_argument('--trace-firmware', action='store_true', help='expect the firmware-only trace boot.img')
    args = parser.parse_args()
    try:
        result = receive(**vars(args))
    except (OSError, ValueError, struct.error, zipfile.BadZipFile, zlib.error,
            subprocess.CalledProcessError, NotImplementedError, EOFError) as error:
        parser.exit(1, f'FAIL: {error}\n')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
