#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Pair a verified dagu boot's compressed RAM disk with a plaintext firmware-only boot.

Use independently trusted SHA-256 digests for both local Android v1 files.
Only the container and packed layout are checked here. Check the original
payload and both firmware builds separately before using the result.
No decryption, mounting, device access or external tools are involved.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import windows_boot as boot
from receive_sealed_boot import check_digest, new_output, publish, single_file

require = boot.require
PAGE = boot.PAGE
BOOT_LIMIT = 192 * boot.MIB
KERNEL_LIMIT = 8 * boot.MIB  # Same maximum as ram_firmware.check_boot.


def _content_id(kernel, disk):
    # mkbootimg.write_header v1 includes two empty sections (second and
    # recovery_dtbo). This legacy field is separate from the two SHA-256 pins.
    digest = hashlib.sha1(usedforsecurity=False)
    for section in (kernel, disk, b'', b''):
        digest.update(section)
        digest.update(struct.pack('<I', len(section)))
    return digest.digest() + bytes(12)


def pair(original: bytes, firmware_only: bytes) -> bytes:
    """Combine already authenticated inputs without re-encoding any section."""
    disk = boot.ramdisk(original)
    logical, _ = boot.layout(disk)
    require(logical == 224 * boot.MIB, 'expected 224 MiB dagu macOS RAM disk')

    require(len(firmware_only) >= PAGE, 'missing firmware-only boot header')
    size, = struct.unpack_from('<I', firmware_only, 8)
    require(0 < size <= KERNEL_LIMIT and len(firmware_only) == PAGE + size + (-size % PAGE),
            'invalid firmware-only kernel size or file length')
    body = memoryview(firmware_only)[PAGE:]
    kernel = body[:size]
    require(not any(body[size:]), 'nonzero firmware-only kernel padding')

    # Start from the verified v1 header. The firmware-only container must
    # agree on every other byte, including the OS, command line and padding.
    header = bytearray(original[:PAGE])
    struct.pack_into('<I', header, 8, size)
    header[16:24] = bytes(8)  # No RAM disk means both size and load address are zero.
    header[576:608] = _content_id(kernel, b'')
    require(header == firmware_only[:PAGE], 'inconsistent firmware-only v1 header or content ID')

    padding = -len(disk) % PAGE
    require(len(firmware_only) + len(disk) + padding <= BOOT_LIMIT, 'paired boot exceeds 192 MiB')
    header[16:24] = original[16:24]
    header[576:608] = _content_id(kernel, disk)
    result = b''.join((header, body, disk, bytes(padding)))
    require(boot.ramdisk(result) == disk, 'paired RAM disk changed')
    return result


def pair_files(original, original_sha256, firmware_only, firmware_sha256, output):
    for digest in (original_sha256, firmware_sha256):
        require(re.fullmatch('[0-9a-fA-F]{64}', digest), 'provide two independent SHA-256 digests')
    dest = new_output(output)
    source = boot.read_file(single_file(original, BOOT_LIMIT), BOOT_LIMIT)
    check_digest(source, original_sha256, 'original boot')
    limit = PAGE + KERNEL_LIMIT
    firmware = boot.read_file(single_file(firmware_only, limit), limit)
    check_digest(firmware, firmware_sha256, 'firmware-only boot')
    result = pair(source, firmware)
    disk = boot.ramdisk(result)
    size, = struct.unpack_from('<I', firmware, 8)
    digest = hashlib.sha256(result).hexdigest()
    publish(dest, result, digest)  # Verify staged bytes before exclusive publication.
    return dict(original_sha256=original_sha256.lower(), firmware_sha256=firmware_sha256.lower(),
                kernel_bytes=size, kernel_sha256=hashlib.sha256(firmware[PAGE:PAGE+size]).hexdigest(),
                ramdisk_bytes=len(disk), ramdisk_sha256=hashlib.sha256(disk).hexdigest(),
                boot_bytes=len(result), boot_sha256=digest, hardware_tested=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--original', type=Path, required=True, help='verified original complete boot.img')
    parser.add_argument('--original-sha256', required=True)
    parser.add_argument('--firmware-only', type=Path, required=True, help='plaintext boot.img with no ramdisk')
    parser.add_argument('--firmware-sha256', required=True)
    parser.add_argument('--output', type=Path, required=True, help='new local output file')
    try:
        report = pair_files(**vars(parser.parse_args()))
    except (OSError, ValueError, struct.error) as error:
        parser.exit(1, f'FAIL: {error}\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
