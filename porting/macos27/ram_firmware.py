"""Build dagu UEFI for the PC-backed root and check the FD inside Android boot v1.

Operates on a disposable Mu-Silicium checkout. Never opens any device or
changes the UniXNU tree. Keep EFI variables in RAM and keep the superfloppy
FAT/DiskIo stack. Exclude physical storage, GPT repair, logging to FAT, and
the mass-storage and FFU provisioning applications from the firmware volume.
"""
import argparse
from contextlib import contextmanager
import hashlib
import lzma
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import uuid
import zlib

PKG = 'Platforms/Xiaomi/daguPkg/'
SIL = 'Silicon/Silicium/SiliciumPkg/'
CONFIG = PKG + 'Library/ConfigurationMapLib/ConfigurationMapLib.c'
DISK = {'SdccDxe', 'UFSDxe', 'UsbMsdDxe', 'UsbMassStorageDxe', 'PartitionDxe'}
FILTERS = {
    PKG + 'Include/APRIORI.inc': DISK,
    PKG + 'Include/DXE.inc': DISK | {'DaguLogDxe'},
    'Silicon/Qualcomm/QcomPkg/Extra.fdf.inc': {'MassStorage'},
    SIL + 'Extra.fdf.inc': {'UFPLoader', 'ufpdevicefw'},
}
BLOCKED = {
    'SdccDxe': 'F10F76DB-42C1-533F-34A8-69BE24653110',
    'UFSDxe': '0D35CD8E-97EA-4F9A-96AF-0F0D89F76567',
    'UsbMsdDxe': '5AF77F10-90DF-4E7E-8325-A17EC09D5443',
    'UsbMassStorageDxe': '9FB4B4A7-42C0-4BCD-8540-9BCC6711F83E',
    'PartitionDxe': '1FA1F39E-FEFF-4AAE-BD7B-38A070A3B609',
    'DaguLogDxe': '3F8D2A61-9C47-4B15-8E63-7A2B5C4D9E08',
    'MassStorage': 'FB14ECD8-9432-48B8-A692-AE4BC19D568B',
    'UFPLoader': 'CC680C97-94CE-4C09-A377-4BED5E6E9CB9',
    'ufpdevicefw': '643D4788-63C8-40D2-BD7A-6842E66850D1',
}
NEEDED = {
    'UniXNURamDiskDxe': '75CA63AD-FBAE-4A06-92A0-F937C671251D',
    'UniXNUDxe': '29B950CF-586D-49EA-9D71-F88645CCDAF6',
    'UniXNU': '9B665204-A133-47A2-9396-9E2B370A4E25',
    'DarwinBoot': '1B64AF87-8415-4B57-9B16-680D70913B9F',
    'Fat': '961578FE-B6B7-44C3-AF35-6BC705CD2B1F',
    'DiskIoDxe': '6B38F7B4-AD98-40E9-9093-ACA2B5A253C4',
}
GUID = uuid.UUID('EE4E5898-3914-4259-9D6E-DC7BD79403CF').bytes_le
FD_SIZE = 3 << 20
DTB_SHA256 = '11debe3bfdbd6b3fde6ada8a70099736fd3795621a94eafdd225e2479b929784'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def update(name, data):
    source = data.decode('utf-8')
    if name == CONFIG:
        pattern = r'("EnableLogFsSyncInRetail",\s*)0x1(?=\s*})'
        result, n = re.subn(pattern, r'\g<1>0x0', source)
        require(n == 1, 'missing log sync setting')
        return result.encode()
    remove = FILTERS[name]
    kept, dropped = [], []
    for line in source.splitlines(keepends=True):
        m = re.match(r'^\s*INF\s+\S*/([^/\s]+)\.inf\s*(?:#.*)?$', line)
        if m and m[1] in remove:
            dropped.append(m[1])
        else:
            kept.append(line)
    require(sorted(dropped) == sorted(remove), f'unexpected {name} entries: {dropped}')
    result = ''.join(kept)
    if name == PKG + 'Include/DXE.inc':
        for keep in (*NEEDED, 'EnglishDxe', 'BdsDxe', 'VariableRuntimeDxe'):
            require(result.count('/' + keep + '.inf') == 1, 'missing ' + keep)
    return result.encode()


@contextmanager
def staged(root):
    root = root.resolve(strict=True)
    dsc = (root / (SIL + 'SiliciumPkg.dsc.inc')).read_text(encoding='utf-8')
    require(re.findall(r'^\s*\w+\.PcdEmuVariableNvModeEnable\s*\|\s*(\w+)', dsc, re.M) == ['TRUE'],
            'expected emulated EFI variables')
    plan = {}
    for name in (*FILTERS, CONFIG):
        path = root / name
        require(path.resolve(strict=True) == path and path.is_file() and path.stat().st_nlink == 1,
                'expected a regular firmware source file')
        old = path.read_bytes()
        plan[path] = old, update(name, old)
    changed = []
    try:
        for path, (_, new) in plan.items():
            changed.append(path)
            path.write_bytes(new)
        yield
    finally:
        for path in reversed(changed):
            path.write_bytes(plan[path][0])


def check_volume(data):
    # FV_IMAGE can have a normal or extended section header and alignment pad.
    pos = data.find(b'_FVH', 40)
    require(40 <= pos <= 65576, 'missing FVMAIN')
    base = pos - 40
    size, = struct.unpack_from('<Q', data, base + 32)
    header, = struct.unpack_from('<H', data, base + 48)
    ext, = struct.unpack_from('<H', data, base + 52)
    require(56 <= header < size <= len(data)-base, 'bad FV geometry')
    fv = memoryview(data)[base:base+size]
    start = header
    if ext:
        require(ext + 20 <= size, 'bad FV extended header')
        start = max(start, ext + struct.unpack_from('<I', fv, ext+16)[0])
    cursor = (start + 7) & ~7
    names = set()
    while cursor + 24 <= size:
        h = fv[cursor:cursor+24]
        if bytes(h) == b'\xff'*24:
            break
        n = int.from_bytes(h[20:23], 'little')
        if h[19] & 1:
            n, = struct.unpack_from('<Q', fv, cursor+24)
            require(n >= 32, 'short extended FFS')
        require(24 <= n <= size-cursor, 'invalid FFS file length')
        if h[18] != 0xf0:  # FFS_PAD
            names.add(bytes(h[:16]))
        cursor += (n + 7) & ~7
    require(all(b == 0xff for b in fv[cursor:]), 'unexpected FV tail')
    for name, value in BLOCKED.items():
        require(uuid.UUID(value).bytes_le not in names, 'physical storage or logging driver present: ' + name)
    for name, value in NEEDED.items():
        require(uuid.UUID(value).bytes_le in names, 'missing RAM boot driver: ' + name)
    return len(names)


def check_fd(fd):
    require(len(fd) == FD_SIZE, 'unexpected dagu FD size')
    # The same codec GUID can also occur in SEC. Only decode GUID-defined sections.
    sections = []
    for match in re.finditer(re.escape(GUID), fd):
        i = match.start()
        if i < 4 or fd[i-1] != 2:
            continue
        start = i - 4
        size = int.from_bytes(fd[start:i-1], 'little')
        off, attrs = struct.unpack_from('<HH', fd, i+16)
        if 24 <= off < size <= len(fd)-start and attrs & 1:
            sections.append(fd[start+off:start+size])
    require(len(sections) == 1, 'expected one LZMA-guided FVMAIN')
    decoder = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE, memlimit=128 << 20)
    raw = decoder.decompress(sections[0], max_length=32 << 20)
    require(decoder.eof and len(raw) < 32 << 20, 'incomplete or oversized FVMAIN')
    count = check_volume(raw)
    digest = hashlib.sha256(fd).hexdigest()
    print(f'PASS RAM firmware: {count} files, {len(NEEDED)} required, {len(BLOCKED)} excluded, FD {digest}',
          file=sys.stderr)
    return digest


def check_boot(data):
    require(data[:8] == b'ANDROID!' and struct.unpack_from('<II', data, 36) == (4096, 1), 'expected boot v1')
    n, = struct.unpack_from('<I', data, 8)
    require(0 < n <= 8 << 20 and len(data) >= 4096+n, 'bad firmware transport')
    decoder = zlib.decompressobj(31)
    image = decoder.decompress(data[4096:4096+n], FD_SIZE + 1048576)
    require(decoder.eof and FD_SIZE < len(image) < FD_SIZE + 1048576 and
            decoder.unused_data[:4] == b'\xd0\x0d\xfe\xed', 'bad BootShim, FD or DTB transport')
    require(len(image) == FD_SIZE + 112 and image[56:60] == b'ARM\x64' and
            struct.unpack_from('<QQ', image, 8) == (0x9FC00000, len(image)), 'wrong dagu ARM64 image header')
    dtb = decoder.unused_data
    require(len(dtb) >= 40 and struct.unpack_from('>I', dtb, 4)[0] == len(dtb) and
            hashlib.sha256(dtb).hexdigest() == DTB_SHA256, 'wrong or concatenated dagu DTB')
    return check_fd(image[-FD_SIZE:])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument('--build', type=Path, help='disposable uefi-dagu checkout')
    group.add_argument('--boot', type=Path)
    group.add_argument('--fd', type=Path)
    args, command = p.parse_known_args()
    if args.build:
        require(command[:1] == ['--'] and len(command) > 1, 'supply the firmware build after --')
        env = dict(os.environ, UNIXNU_FIRMWARE_DEFINES='DAGU_RAM_FIRMWARE=1')
        with staged(args.build):
            subprocess.run(command[1:], env=env, check=True)
        check_fd((args.build / 'Build/daguPkg/RELEASE_CLANGPDB/FV/SILICIUM_UEFI.fd').read_bytes())
    else:
        require(not command, 'unexpected arguments')
        from windows_boot import read_file
        if args.fd:
            check_fd(read_file(args.fd, FD_SIZE))
        else:
            check_boot(read_file(args.boot, 192 << 20))


if __name__ == '__main__':
    main()
