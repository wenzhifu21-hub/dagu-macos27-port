#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Check a local extracted modem directory for dagu ADSP and SLPI split firmware.

Only the small MDT headers are parsed. Segment payloads are never read.
No disk image, device, firmware loader, cryptography or network is involved.
"""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from recover_signed_root import checked_directory
from serve_usb_root import hold
from windows_boot import require


# DaguAudioBoard.h, DaguAdspLoad.h and DaguSlpiCore.h.
# Values are checked against the driver definitions by test_dsp_inputs.py.
PROFILES = {
    'adsp': (0x8BB00000, 0x02500000, 0x8000),
    'slpi': (0x88C00000, 0x02F00000, 0x10000),
}
META_MAX = 0x10000
MAX_HEADERS = 64
PAGE = 4096


def parse_mdt(data, component):
    """Mirror qcom_mdt_parse, qcom_mdt_check_carveout and split QcomPasSource."""
    base, capacity, limit = PROFILES[component]
    require(52 <= len(data) <= limit, f'MDT length outside 52..{limit} bytes')
    require(data[:4] == b'\x7fELF' and data[4] in (1, 2) and data[5] == 1,
            'expected little-endian ELF32 or ELF64')
    bits = 32 if data[4] == 1 else 64
    header_size, entry_size = (52, 32) if bits == 32 else (64, 56)
    require(len(data) >= header_size, 'truncated ELF header')
    if bits == 32:
        offset, size, count = struct.unpack_from('<I10xHH', data, 28)
    else:
        offset, size, count = struct.unpack_from('<Q14xHH', data, 32)
    end = offset + size * count
    require(1 <= count <= MAX_HEADERS and size == entry_size and
            header_size <= offset and end <= len(data), 'invalid ELF program header table')

    loads = []
    hash_segment = None
    relocatable = False
    for i in range(count):
        pos = offset + i * size
        if bits == 32:
            kind, start, _, address, length, memory, flags, _ = struct.unpack_from('<8I', data, pos)
        else:
            kind, flags, start, _, address, length, memory, _ = struct.unpack_from('<II6Q', data, pos)
        if i == 0:
            header_size = max(end, length)
            require(header_size <= len(data), 'MDT header extent exceeds file length')
        if (flags & (7 << 24)) == (2 << 24):
            if hash_segment is None:
                hash_segment = i, start, length
        elif kind == 1 and memory:
            require(length <= memory and address + memory < 1 << bits, f'invalid PT_LOAD {i}')
            relocatable |= bool(flags & (1 << 27))
            loads.append((i, address, address + memory, length))

    require(loads, 'no loadable segments')
    low, high = min(row[1] for row in loads), max(row[2] for row in loads)
    require(high <= (1 << 64) - PAGE, 'page alignment would overflow')
    span = high - low
    require(span <= capacity and (relocatable or base <= low <= high <= base + capacity),
            f'loadable segments outside {component} memory reservation')
    require(hash_segment and hash_segment[2], 'missing or empty hash segment')
    index, start, length = hash_segment
    require(header_size + length <= META_MAX, 'metadata exceeds 64 KiB')
    # QcomPas.cpp reads the first hash from the MDT only at exactly header_size.
    # Check the actual file length, even when a zero-filled staging buffer could
    # conceal a truncated inline hash. No BSS-only or PT_NULL payload is needed.
    inline = start == header_size
    required = {i: n for i, _, _, n in loads if n}
    if inline:
        require(header_size + length <= len(data), 'truncated inline hash segment')
    else:
        required[index] = length
    return {
        'elf_bits': bits, 'program_headers': count, 'loadable_segments': len(loads),
        'relocatable': relocatable, 'span_bytes': span, 'mdt_bytes': len(data),
        'header_bytes': header_size, 'metadata_bytes': header_size + length,
        'hash_source': 'mdt' if inline else f'{component}.b{index:02d}',
        'required_bytes': {f'{component}.b{i:02d}': n for i, n in sorted(required.items())},
    }


def child(directory, name):
    # FAT names are case-insensitive. Refuse ambiguous extracted copies.
    matches = [item for item in directory.iterdir() if item.name.isascii() and item.name.lower() == name]
    require(matches, f'missing {name}')
    require(len(matches) == 1, f'ambiguous {name}')
    return matches[0]


def inspect_component(directory, component):
    filename = component + '.mdt'
    try:
        with ExitStack() as stack:
            _, stream, size = hold(stack, child(directory, filename), PROFILES[component][2])
            data = stream.read(size + 1)
            require(len(data) == size, 'MDT changed during read')
            report = parse_mdt(data, component)
    except (ValueError, OSError) as error:
        return {'ok': False, 'errors': [f'{filename} ({error})']}

    report['errors'] = []
    report['found_bytes'] = {}
    for name, minimum in report['required_bytes'].items():
        try:
            with ExitStack() as stack:
                _, _, length = hold(stack, child(directory, name), 0xffffffff)
                report['found_bytes'][name] = length
                require(length >= minimum, f'{length} bytes available, need {minimum}')
        except (OSError, ValueError) as error:
            report['errors'].append(f'{name} ({error})')
    report['ok'] = not report['errors']
    return report


def inspect(root, component='both'):
    directory = checked_directory(root)
    if directory.name.lower() != 'image':
        directory = checked_directory(child(directory, 'image'))
    names = PROFILES if component == 'both' else (component,)
    reports = {name: inspect_component(directory, name) for name in names}
    return {'ok': all(item['ok'] for item in reports.values()),
            'scope': 'offline file layout only', 'components': reports}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path, help='one extracted modem directory or its image subdirectory')
    parser.add_argument('--component', choices=['both', *PROFILES], default='both')
    args = parser.parse_args(argv)
    try:
        result = inspect(args.directory, args.component)
    except (OSError, ValueError) as error:
        result = {'ok': False, 'error': str(error)}
    print(json.dumps(result, indent=2))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
