# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Check the dagu 26C5035r trust bundle before handing it to DarwinBoot."""
import hashlib
import struct


def verify_code_pages(data):
    """Read the primary CodeDirectory of our thin, ad-hoc signed 4K arm64e tools.

    Recheck the ordinary file slots and return the SHA-256 CDHash. The build
    host's codesign --strict checks special slots, resources and bundle seals.
    """
    if len(data) < 32 or struct.unpack_from('<II', data) != (0xfeedfacf, 0x0100000c):
        raise ValueError('expected thin Mach-O')
    commands, size = struct.unpack_from('<II', data, 16)
    end, cursor = 32 + size, 32
    if end > len(data) or not 1 <= commands <= size // 8:
        raise ValueError('invalid Mach-O command area')
    signature = None
    for _ in range(commands):
        if cursor + 8 > end:
            raise ValueError('truncated load command')
        kind, length = struct.unpack_from('<II', data, cursor)
        if length < 8 or length % 8 or cursor + length > end:
            raise ValueError('invalid load command')
        if kind == 0x1d:
            if signature or length != 16:
                raise ValueError('invalid or duplicate LC_CODE_SIGNATURE')
            signature = struct.unpack_from('<II', data, cursor + 8)
        cursor += length
    if cursor != end or not signature:
        raise ValueError('missing signature or mismatched command size')
    at, size = signature
    if at < end or size < 20 or at + size != len(data):
        raise ValueError('invalid embedded signature range')
    blob = memoryview(data)[at:]
    magic, length, count = struct.unpack_from('>III', blob)
    if magic != 0xfade0cc0 or not 1 <= count <= 64 or not 12 + 8 * count <= length <= size:
        raise ValueError('invalid signature index')
    entries = {}
    for i in range(count):
        kind, offset = struct.unpack_from('>II', blob, 12 + 8 * i)
        if kind in entries or not 12 + 8 * count <= offset <= length - 8:
            raise ValueError('invalid signature entry')
        n, = struct.unpack_from('>I', blob, offset + 4)
        if not 8 <= n <= length - offset:
            raise ValueError('invalid signature blob size')
        entries[kind] = blob[offset:offset+n]
    cd = entries.get(0, b'')
    if len(cd) < 88:
        raise ValueError('missing primary CodeDirectory')
    magic, _, version, flags, start, ident, special, slots, limit, width, algo, _, shift = struct.unpack_from(
        '>9I4B', cd)
    # This profile uses a contiguous 32-bit code limit and 4096-byte pages.
    if (magic != 0xfade0c02 or version < 0x20400 or not (flags & 2)
            or (width, algo, shift) != (32, 2, 12) or limit != at
            or struct.unpack_from('>I', cd, 44)[0] or slots != (limit + 4095) // 4096
            or not 88 <= ident < start - width * special or start + slots * width != len(cd)):
        raise ValueError('unexpected CodeDirectory geometry')
    for index in range(slots):
        lo = 4096 * index
        digest = hashlib.sha256(data[lo:min(limit, lo + 4096)]).digest()
        pos = start + index * width
        if digest != cd[pos:pos + width]:
            raise ValueError(f'CodeDirectory page {index} digest mismatch')
    return hashlib.sha256(cd).hexdigest()[:40]


def verify_owner_files(files, owners):
    computed = [verify_code_pages(body) for _, mode, body in files if mode == 0o755]
    if not computed or tuple(sorted(computed)) != tuple(owners):
        raise ValueError('runtime executables do not match owner trust entries')


def validate_bundle(blob, expected_owner_count=2):
    """Return sorted owner CDHashes as lowercase hex strings, or raise ValueError.

    Mirror DarwinBoot.c ValidTrustCaches and its 16 MiB file limit. The dagu
    packer emits exactly three original IPSW modules and one owner module.
    The caller still checks the original module bytes and signed executables.
    """
    if type(expected_owner_count) is not int or expected_owner_count <= 0:
        raise ValueError('expected_owner_count must be a positive integer')
    if not isinstance(blob, (bytes, bytearray, memoryview)):
        raise ValueError('trust cache must be binary')
    view = memoryview(blob)
    if not view.c_contiguous or not 20 <= view.nbytes <= 16 * 1024**2:
        raise ValueError('invalid trust cache size or layout')
    data = view.cast('B')
    count, *offsets = struct.unpack_from('<5I', data)
    if count != 4 or offsets[0] != 20:
        raise ValueError('expected three IPSW trust modules followed by the owner module')
    offsets.append(len(data))
    owner = []
    for index, name in enumerate(('Static', 'System', 'App', 'owner')):
        start, end = offsets[index:index + 2]
        if start < 20 or start % 4 or end > len(data) or end - start < 24:
            raise ValueError(f'{name} trust module has invalid offsets')
        version, _, entries = struct.unpack_from('<I16sI', data, start)
        if version != 2 or end - start != 24 + 24 * entries:
            raise ValueError(f'{name} trust module has invalid version or length')
        if name == 'owner' and entries != expected_owner_count:
            raise ValueError(f'expected {expected_owner_count} owner CDHashes, found {entries}')
        previous = None
        for at in range(start + 24, end, 24):
            digest = bytes(data[at:at + 20])
            if not 1 <= data[at + 20] <= 4:
                raise ValueError(f'{name} trust module has invalid hash type')
            if previous is not None and previous >= digest:
                raise ValueError(f'{name} CDHashes must be strictly increasing')
            previous = digest
            if name == 'owner':
                # UniXNU scripts/trust-append-module.py writes only these attributes.
                if data[at + 20:at + 24] != b'\x02\0\0\0':
                    raise ValueError('unexpected owner CDHash attributes')
                owner.append(digest.hex())
    return tuple(owner)
