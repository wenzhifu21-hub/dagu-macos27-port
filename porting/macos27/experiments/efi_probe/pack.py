#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build/read back a single read-only diagnostic EFI on dagu's pinned RAM-only firmware."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import sys
import tomllib

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
import windows_boot as boot
from experiments.pair_trace_boot import _content_id
from receive_sealed_boot import check_digest, new_output, publish, single_file

require = boot.require
FIRMWARE_SHA256 = '2266a7630c9f15c8f1ea192a147d3ef0bc20d7f94b3160fab0c6da324b0de8d1'
FD_SHA256 = '27862140bcad5044e9c780e1838d5fde5993a6af537293ad5aa377a9d5a03d3e'
EFI_LIMIT = 4 * boot.MIB
FAT_SIZE = 64 * boot.MIB
SECTOR = 512
RESERVED = 32
FAT_SECTORS = 1024
DATA = (RESERVED + 2 * FAT_SECTORS) * SECTOR
CLUSTERS = (FAT_SIZE - DATA) // SECTOR
LABEL = b'DAGUPROBE  '
ALIAS = b'UNIXNU~1TOM'
MENU = b'''version = 1
[boot]
default = "probe"
timeout = 2
fallback_timeout = 3600
connect_all = false
[[entry]]
id = "probe"
title = "dagu read-only EFI probe"
type = "efi"
path = "PROBE.EFI"
'''


def _check_efi(efi):
    """Accept an AArch64 PE32+ EFI application with a file-backed instruction at entry."""
    require(64 <= len(efi) <= EFI_LIMIT and efi[:2] == b'MZ', 'expected diagnostic EFI file')
    pe, = struct.unpack_from('<I', efi, 60)
    require(64 <= pe <= len(efi) - 24 and efi[pe:pe+4] == b'PE\0\0', 'bad EFI PE header')
    machine, nsec, opt, flags = struct.unpack_from('<HH12xHH', efi, pe + 4)
    hdr = pe + 24
    section = hdr + opt
    require(machine == 0xaa64 and flags & 2 and 1 <= nsec <= 96 and opt >= 112
            and section + 40*nsec <= len(efi), 'expected executable ARM64 PE')
    magic, entry, size, headers, subsystem = struct.unpack_from('<H14xI36xII4xH', efi, hdr)
    require(magic == 0x20b and subsystem == 10 and section + 40*nsec <= headers <= len(efi)
            and headers <= entry < size <= 16*boot.MIB and entry % 4 == 0,
            'expected PE32+ EFI application')
    executable = 0
    file_ranges, virtual_ranges = [], []
    for i in range(nsec):
        vs, va, length, filepos, attrs = struct.unpack_from('<4I12xI', efi, section + i*40 + 8)
        require(va >= headers and va + max(vs, length) <= size and (not length or
                headers <= filepos <= len(efi) - length), 'invalid EFI section bounds')
        if length:
            file_ranges.append((filepos, filepos + length))
        virtual_ranges.append((va, va + max(vs, length)))
        if va <= entry and entry + 4 <= va + min(vs, length) and attrs & 0x20000000:
            executable += 1
    for ranges in (file_ranges, virtual_ranges):
        ranges.sort()
        require(all(prev[1] <= cur[0] for prev, cur in zip(ranges, ranges[1:])), 'overlapping EFI sections')
    require(executable == 1, 'bad EFI entry point')


def _entry(alias, attr, first, size=0):
    require(len(alias) == 11, 'invalid FAT alias')
    record = bytearray(32)
    record[:11] = alias
    record[11] = attr
    for offset in (16, 18, 24):
        struct.pack_into('<H', record, offset, 0x21)  # 1980-01-01
    struct.pack_into('<H', record, 20, first >> 16)
    struct.pack_into('<HI', record, 26, first & 0xffff, size)
    return record


def _config_lfn():
    # UniXNUPkg.dec requires unixnu.toml. Its four-letter extension needs one VFAT slot.
    checksum = 0
    for byte in ALIAS:
        checksum = ((checksum >> 1) + ((checksum & 1) << 7) + byte) & 255
    text = 'unixnu.toml\0\uffff'.encode('utf-16le')
    return b'\x41' + text[:10] + bytes((15, 0, checksum)) + text[10:22] + b'\0\0' + text[22:]


def pack_fat(efi: bytes, *, standalone: bool = False) -> bytes:
    """Create a deterministic FAT32 superfloppy. Standalone mode is for QEMU only."""
    _check_efi(efi)
    raw = bytearray(FAT_SIZE)
    fat = memoryview(raw)[RESERVED*SECTOR:(RESERVED + FAT_SECTORS)*SECTOR]
    struct.pack_into('<II', fat, 0, 0x0ffffff8, 0x0fffffff)
    next_free = 2

    def put(contents):
        nonlocal next_free
        first = next_free
        next_free += (len(contents) + SECTOR - 1) // SECTOR
        require(first < next_free <= CLUSTERS + 2, 'FAT overflow')
        start = DATA + (first - 2) * SECTOR
        raw[start:start + len(contents)] = contents
        for cluster in range(first, next_free):
            link = cluster + 1 if cluster + 1 < next_free else 0x0fffffff
            struct.pack_into('<I', fat, 4*cluster, link)

    # Root = 2, EFI = 3, BOOT or UniXNU = 4, menu = 5 (only for the UniXNU path).
    put(_entry(LABEL, 8, 0) + _entry(b'EFI        ', 16, 3))
    put(_entry(b'.          ', 16, 3) + _entry(b'..         ', 16, 0)
        + _entry(b'BOOT       ' if standalone else b'UNIXNU     ', 16, 4))
    files = _entry(b'.          ', 16, 4) + _entry(b'..         ', 16, 3)
    if standalone:
        files += _entry(b'BOOTAA64EFI', 0x21, 5, len(efi))
    else:
        require(len(MENU) <= SECTOR, 'menu exceeds fixed allocation')
        files += _config_lfn() + _entry(ALIAS, 0x21, 5, len(MENU))
        files += _entry(b'PROBE   EFI', 0x21, 6, len(efi))
    put(files)
    if not standalone:
        put(MENU)
    put(efi)
    raw[(RESERVED + FAT_SECTORS)*SECTOR:DATA] = fat

    raw[:11] = b'\xeb\x58\x90MSWIN4.1'
    struct.pack_into('<HBHBHHBHHHII', raw, 11, SECTOR, 1, RESERVED, 2, 0, 0,
                     0xf8, 0, 63, 255, 0, FAT_SIZE // SECTOR)
    struct.pack_into('<IHHIHH', raw, 36, FAT_SECTORS, 0, 0, 2, 1, 6)
    struct.pack_into('<BBBI11s8s', raw, 64, 0x80, 0, 0x29, 0x44414755, LABEL, b'FAT32   ')
    raw[510:512] = b'\x55\xaa'
    struct.pack_into('<I', raw, SECTOR, 0x41615252)
    struct.pack_into('<III', raw, SECTOR + 484, 0x61417272, CLUSTERS + 2 - next_free, next_free)
    struct.pack_into('<I', raw, SECTOR + 508, 0xaa550000)
    raw[6*SECTOR:8*SECTOR] = raw[:2*SECTOR]
    return bytes(raw)


def _verify_fat(raw, efi, *, standalone=False):
    """Inspect paths and file bytes via the independent FAT reader used on Windows."""
    fat = boot.Fat32(raw)
    root = fat.directory(fat.root)
    require(set(root) == {'efi'}, 'unexpected FAT root contents')
    top = fat.subdir(root, 'efi')
    dirname = 'boot' if standalone else 'unixnu'
    require(set(top) == {dirname}, 'unexpected EFI directory contents')
    files = fat.subdir(top, dirname)
    if standalone:
        require(set(files) == {'bootaa64.efi'}, 'unexpected standalone contents')
    else:
        require(set(files) == {'unixnu.toml', 'unixnu~1.tom', 'probe.efi'} and
                files['unixnu.toml'] == files['unixnu~1.tom'], 'unexpected diagnostic menu contents')
        menu = fat.file(files, 'unixnu.toml', menu=True)
        require(menu == tomllib.loads(MENU.decode('ascii')), 'invalid probe menu')
    app = 'bootaa64.efi' if standalone else 'probe.efi'
    check_digest(efi, fat.file(files, app), 'FAT EFI')
    # Including file attributes, padding, free space and unused FAT entries.
    require(raw == pack_fat(efi, standalone=standalone), 'noncanonical diagnostic FAT')


def _efi_chunk(data):
    """UEFI compression v1 (PBIT=4). Only a literal alphabet and constant zero runs are needed.

    See microsoft/mu_basecore cfb93724, MdePkg/Library/BaseUefiDecompressLib/
    BaseUefiDecompressLib.c, ReadPTLen, ReadCLen, DecodeC and Decode.
    """
    require(len(data) == boot.MIB, 'expected one full EFI chunk')
    output = bytearray()
    pending = bits = 0

    def emit(value, width):
        nonlocal pending, bits
        combined = (pending << width) | value
        count, bits = divmod(bits + width, 8)
        output.extend((combined >> bits).to_bytes(count, 'big'))
        pending = combined & ((1 << bits) - 1)

    group = 32 * 1024
    zero = bytes(group)
    for pos in range(0, len(data), group):
        block = data[pos:pos+group]
        if block == zero:
            # First 256 NULs, then 127 overlapping matches of length 256
            # (symbol 509) at distance one. No history before this group.
            for count, symbol in ((256, 0), (127, 509)):
                emit(count, 16)
                emit(0, 10)        # constant extra set
                emit(symbol, 18)   # no code lengths, one constant 9-bit symbol
                emit(0, 8)         # no distance lengths, distance symbol 0
        else:
            emit(group, 16)
            emit(10, 10)           # constant meta symbol 10 means code length 8
            emit(256, 9)           # 256 literal symbols, no match symbols
            emit(0, 8)             # constant distance symbol 0
            emit(int.from_bytes(block, 'big'), group * 8)
    if bits:
        output.append(pending << (8 - bits))
    output.append(0)
    return boot.PAIR.pack(len(output), len(data)) + output


def _packed(raw):
    require(len(raw) == FAT_SIZE, 'unexpected diagnostic disk size')
    count = FAT_SIZE // boot.MIB
    stream = bytearray(boot.HEADER.pack(b'UNXNFAT1', FAT_SIZE, boot.MIB, count))
    stream.extend(bytes(count * boot.PAIR.size))
    zero = bytes(boot.MIB)
    empty = _efi_chunk(zero)
    for i in range(count):
        chunk = raw[i*boot.MIB:(i+1)*boot.MIB]
        encoded = empty if chunk == zero else _efi_chunk(chunk)
        boot.PAIR.pack_into(stream, boot.HEADER.size + i*boot.PAIR.size, len(stream), len(encoded))
        stream.extend(encoded)
        stream.extend(bytes(-len(stream) % 8))
    return bytes(stream)


def _android(firmware, disk):
    """Preserve the exact v1 kernel transport and existing Android header metadata."""
    page = boot.PAGE
    require(len(firmware) >= page and firmware[:8] == b'ANDROID!', 'bad firmware-only header')
    n, = struct.unpack_from('<I', firmware, 8)
    require(0 < n <= 8*boot.MIB and len(firmware) == page + n + (-n % page)
            and not any(firmware[page+n:]) and not any(firmware[16:24]), 'expected firmware only')
    kernel = memoryview(firmware)[page:page+n]
    require(firmware[576:608] == _content_id(kernel, b''), 'bad firmware content ID')
    header = bytearray(firmware[:page])
    struct.pack_into('<II', header, 16, len(disk), 0x1000000)
    header[576:608] = _content_id(kernel, disk)
    return b''.join((header, firmware[page:], disk, bytes(-len(disk) % page)))


def build(firmware, efi, efi_sha256, *, existing=None):
    """Authenticate inputs and verify the complete canonical output before publication."""
    require(re.fullmatch('[a-fA-F0-9]{64}', efi_sha256), 'expected independent EFI SHA-256')
    check_digest(efi, efi_sha256, 'input EFI')
    check_digest(firmware, FIRMWARE_SHA256, 'firmware-only 52292869485')
    import ram_firmware
    require(ram_firmware.check_boot(firmware, require_trace=True, panel=True) == FD_SHA256,
            'unexpected dagu firmware FD')
    disk = _packed(pack_fat(efi))
    image = _android(firmware, disk)
    if existing is not None:
        require(existing == image, 'diagnostic image differs from canonical build')
        image = existing
    checked = boot.ramdisk(image)
    require(checked == disk and image[boot.PAGE:len(firmware)] == firmware[boot.PAGE:],
            'Android v1 readback differs')
    raw = boot.decode(checked)
    _verify_fat(raw, efi)
    return image, dict(firmware_run=52292869485, firmware_sha256=FIRMWARE_SHA256, fd_sha256=FD_SHA256,
                       efi_sha256=efi_sha256.lower(), efi_bytes=len(efi),
                       menu_sha256=hashlib.sha256(MENU).hexdigest(), fat_bytes=len(raw),
                       fat_sha256=hashlib.sha256(raw).hexdigest(), ramdisk_bytes=len(disk),
                       ramdisk_sha256=hashlib.sha256(disk).hexdigest(), boot_bytes=len(image),
                       boot_sha256=hashlib.sha256(image).hexdigest(),
                       xnu_included=False, hardware_tested=False)


def run(*, firmware_only, efi, efi_sha256, output=None, verify=None):
    require((output is None) != (verify is None), 'choose a new output or existing image')
    dest = new_output(output) if output is not None else None

    def read(path, limit):
        return boot.read_file(single_file(path, limit), limit)

    firmware = read(firmware_only, 8*boot.MIB + boot.PAGE)
    app = read(efi, EFI_LIMIT)
    existing = read(verify, 16*boot.MIB) if verify is not None else None
    image, report = build(firmware, app, efi_sha256, existing=existing)
    if dest is not None:
        publish(dest, image, report['boot_sha256'])
        require(read(dest, 16*boot.MIB) == image, 'published file readback differs')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--firmware-only', type=Path, required=True, help='pinned run 52292869485 boot.img')
    parser.add_argument('--efi', type=Path, required=True, help='audited AArch64 EFI diagnostic')
    parser.add_argument('--efi-sha256', required=True, help='independent SHA-256 from the EFI build')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--output', type=Path, help='new local file, never overwritten')
    mode.add_argument('--verify', type=Path, help='strict readback of an existing local image')
    try:
        print(json.dumps(run(**vars(parser.parse_args())), indent=2))
    except (OSError, ValueError, struct.error) as error:
        parser.exit(1, f'FAIL: {error}\n')


if __name__ == '__main__':
    main()
