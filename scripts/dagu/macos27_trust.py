# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Check the dagu 26C5035r trust bundle before handing it to DarwinBoot."""
import struct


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
