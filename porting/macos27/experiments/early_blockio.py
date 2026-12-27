# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Opt-in dagu RAM firmware experiment. The caller keeps the RAM-only filters.

ScmDxe and TzDxe declare BlockIO in DXE_DEPEX, but APRIORI dispatch skips
those predicates. Insert the existing read-only driver as late as possible
before ScmDxe. This verifies dispatch order only. The entry HOB, FDT, packed
initrd, decompressor and protocol installation all still have to work at boot.
"""
import re
import struct
from uuid import UUID


PCD_INF = b'MdeModulePkg/Universal/PCD/Dxe/Pcd.inf'
SCM_INF = b'Binaries/dagu/QcomPkg/Drivers/TzDxe/ScmDxeLA.inf'
TZ_INF = b'Binaries/dagu/QcomPkg/Drivers/TzDxe/TzDxeLA.inf'
RAM_INF = b'daguPkg/Driver/UniXNURamDiskDxe/UniXNURamDiskDxe.inf'
APRIORI = UUID('FC510EE7-FFDC-11D4-BD41-0080C73C8881').bytes_le
# FFS file GUIDs from dagu FVMAIN. Protocol GUIDs and UI names do not
# identify APRIORI entries.
DRIVERS = {
    'PcdDxe': UUID('80CF7257-87AB-47F9-A3FE-D50B76D89541').bytes_le,
    'UniXNURamDiskDxe': UUID('75CA63AD-FBAE-4A06-92A0-F937C671251D').bytes_le,
    'ScmDxe': UUID('2D7A83E3-E343-4FFB-9109-631F2EE11694').bytes_le,
    'TzDxe': UUID('6925FAD3-E243-4B69-AD61-3F978C8ABC60').bytes_le,
}


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def stage_apriori(data: bytes) -> bytes:
    """Patch the filtered dagu APRIORI.inc once, preserving all other bytes."""
    lines = data.splitlines(keepends=True)
    entries = [(i, line.partition(b'#')[0].strip()) for i, line in enumerate(lines)]
    entries = [(i, s) for i, s in entries if s]
    _require(entries and entries[0][1] == b'APRIORI DXE {' and entries[-1][1] == b'}',
             'expected dagu APRIORI DXE block')
    anchors = {}
    depth = 0
    for i, line in entries[1:-1]:
        directive = line.split(None, 1)[0]
        if directive in (b'!if', b'!else', b'!endif'):
            _require(depth or directive == b'!if', 'unexpected APRIORI conditional')
            depth += (directive == b'!if') - (directive == b'!endif')
            continue
        match = re.fullmatch(rb'INF\s+(\S+\.inf)', line)
        _require(match, 'unexpected APRIORI statement')
        path = match[1]
        name = path.replace(b'\\', b'/').rsplit(b'/', 1)[-1].lower()
        _require(name not in (b'sdccdxe.inf', b'ufsdxe.inf', b'partitiondxe.inf',
                              b'usbmsddxe.inf', b'usbmassstoragedxe.inf', b'dagulogdxe.inf',
                              b'massstorage.inf', b'ufploader.inf', b'ufpdevicefw.inf'),
                 'expected filtered RAM APRIORI')
        _require(name != b'unixnuramdiskdxe.inf', 'RAM driver already in APRIORI')
        if path in (PCD_INF, SCM_INF, TZ_INF):
            _require(not depth and path not in anchors, 'conditional or duplicate APRIORI anchor')
            anchors[path] = i
    _require(not depth and len(anchors) == 3 and anchors[PCD_INF] < anchors[SCM_INF] < anchors[TZ_INF],
             'expected unconditional PcdDxe, ScmDxe and TzDxe in order')
    i = anchors[SCM_INF]
    indent = lines[i][:len(lines[i]) - len(lines[i].lstrip())]
    newline = b'\r\n' if lines[i].endswith(b'\r\n') else b'\n'
    lines.insert(i, indent + b'INF ' + RAM_INF + newline)
    return b''.join(lines)


def _files(raw):
    # Same FV_IMAGE alignment and FV extended header conventions as
    # ram_firmware.check_volume. Here we also need the FFS type and payload.
    base = raw.find(b'_FVH', 40) - 40
    _require(0 <= base <= 65536 and base + 56 <= len(raw), 'missing FVMAIN header')
    size, = struct.unpack_from('<Q', raw, base + 32)
    start, ext = struct.unpack_from('<H2xH', raw, base + 48)
    _require(56 <= start < size <= len(raw) - base, 'invalid FVMAIN geometry')
    fv = memoryview(raw)[base:base + size]
    if ext:
        _require(56 <= ext <= size - 20, 'invalid FV extended header')
        length, = struct.unpack_from('<I', fv, ext + 16)
        _require(20 <= length <= size - ext, 'invalid FV extended header length')
        start = max(start, ext + length)
    pos = (start + 7) & ~7
    while pos + 24 <= size:
        h = fv[pos:pos + 24]
        if h == b'\xff' * 24:
            break
        header = 32 if h[19] & 1 else 24
        _require(header <= size - pos, 'truncated FFS header')
        n = (struct.unpack_from('<Q', fv, pos + 24)[0] if header == 32
             else int.from_bytes(h[20:23], 'little'))
        _require(header <= n <= size - pos, 'invalid FFS length')
        if h[18] != 0xf0:  # EFI_FV_FILETYPE_FFS_PAD
            yield bytes(h[:16]), h[18], fv[pos + header:pos + n]
        pos += (n + 7) & ~7
    _require(all(b == 0xff for b in fv[pos:]), 'unexpected FV tail')


def verify_apriori(raw: bytes) -> None:
    """Check the sole DXE APRIORI RAW section after ram_firmware.check_volume."""
    files = {}
    for guid, kind, payload in _files(raw):
        _require(guid not in files, 'duplicate FFS file GUID')
        files[guid] = kind, payload
    _require(APRIORI in files, 'missing DXE APRIORI file')
    kind, section = files[APRIORI]
    _require(kind == 2 and len(section) >= 4 and section[3] == 0x19,
             'expected DXE APRIORI FREEFORM file with RAW section')
    length = int.from_bytes(section[:3], 'little')
    header = 4
    if length == 0xffffff:
        _require(len(section) >= 8, 'truncated APRIORI extended section')
        length, = struct.unpack_from('<I', section, 4)
        header = 8
    _require(length == len(section) and length > header and (length - header) % 16 == 0,
             'invalid APRIORI GUID list length')
    order = [bytes(section[i:i + 16]) for i in range(header, length, 16)]
    _require(len(set(order)) == len(order), 'duplicate APRIORI entry')
    _require(all(g in files for g in order), 'APRIORI references missing FFS file')
    previous = -1
    for name, guid in DRIVERS.items():
        _require(guid in order and files[guid][0] == 7, 'missing APRIORI driver ' + name)
        index = order.index(guid)
        _require(previous < index, 'unexpected APRIORI order at ' + name)
        previous = index
