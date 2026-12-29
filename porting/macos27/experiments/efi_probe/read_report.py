#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Check one transcribed DAGU 07 screen. No device access or CPU pass claims."""
import argparse
import json
from pathlib import Path
import re
import zlib

TITLE = 'DAGU 07 / EFI / BOOT CPU ONLY'
BASE, SIZE, HEAD = 0xc1004000, 6 << 30, 0x112c4000
WIN_KIB = SIZE >> 10
LIMIT = 1 << 64
FLAGS = r'(YES|NO|\?)'


def check(ok, why):
    if not ok:
        raise ValueError(why)


def group(line, pattern):
    result = re.fullmatch(pattern, line, re.ASCII)
    check(result, 'unexpected line ' + repr(line))
    return result.groups()


def auth(a, b, c, maximum):
    if max(a, b, c) > maximum or sum(v != 0 for v in (a, b, c)) > 1:
        return '?'
    return 'YES' if a or b or c else 'NO'


def features(isar1, isar2, mmfr0):
    address = auth((isar1 >> 4) & 15, (isar1 >> 8) & 15, (isar2 >> 12) & 15, 6)
    generic = auth((isar1 >> 24) & 15, (isar1 >> 28) & 15, (isar2 >> 8) & 15, 1)
    page4 = {0: 'YES', 1: 'YES', 15: 'NO'}.get((mmfr0 >> 28) & 15, '?')
    page16 = {0: 'NO', 1: 'YES', 2: 'YES'}.get((mmfr0 >> 20) & 15, '?')
    return address, generic, page4, page16


def band(row, name, amount, floor, end):
    if row == name + 'NONE':
        check(amount == 0, 'empty band has bytes')
        return None
    a, b = (int(v, 16) for v in group(row, name + r'([0-9A-F]+)-([0-9A-F]+)'))
    check(floor <= a < b <= end and not ((a | b) & 4095)
          and 0 < amount * 1024 <= b - a and amount % 4 == 0, 'invalid memory band')
    return [hex(a), hex(b)]


def bounds(bands, a, b):
    """Possible usable KiB in an interval given the two band totals."""
    smallest = largest = 0
    for span, kib in bands:
        if span is None:
            continue
        start, end = (int(v, 16) for v in span)
        overlap = max(0, min(b, end) - max(a, start)) >> 10
        smallest += max(0, kib - ((end - start) >> 10) + overlap)
        largest += min(kib, overlap)
    return smallest, largest


def memory(rows):
    if len(rows) == 2:
        status, = group(rows[0], r'MAP ERROR ([0-9A-F]{16})')
        check(int(status, 16) and rows[1] == 'NO MEMORY RESULT', 'unexpected error page')
        return {'error': status}
    check(len(rows) == 10, 'incomplete memory report')
    count = int(group(rows[0], r'MAP (\d+) / END EXCLUSIVE / KIB')[0])
    check(1 <= count <= 512, 'bad descriptor count')
    low, high = map(int, group(rows[3], r'LOW (\d+) HIGH (\d+)'))
    lower = band(rows[1], 'LOW  ', low, 0, 1 << 32)
    upper = band(rows[2], 'HIGH ', high, 1 << 32, LIMIT)
    head = group(rows[4], r'V6 C1004000 6G HEAD FREE (YES|NO)')[0] == 'YES'
    usable, slots = map(int, group(rows[5], r'USABLE (\d+) SLOTS (\d+)'))
    gaps, other = map(int, group(rows[6], r'GAPS (\d+) OTHER (\d+)'))
    after = int(group(rows[7], r'AFTER EXCLUSIONS (\d+)')[0])
    first, length = (int(v, 16) for v in group(rows[8], r'FIRST ([0-9A-F]+)\+([0-9A-F]+)'))
    best, best_kib = group(rows[9], r'BEST ([0-9A-F]+) FREE\+LDR (\d+)')
    best, best_kib = int(best, 16), int(best_kib)
    check(not ((usable | gaps | other | after | best_kib) & 3), 'non-page size')
    bands = ((lower, low), (upper, high))
    minimum, maximum = bounds(bands, BASE, BASE + SIZE)
    check(usable + gaps + other == WIN_KIB and after <= usable and minimum <= usable <= maximum,
          'window accounting mismatch')
    if head:
        check(HEAD <= after * 1024 and bounds(bands, BASE, BASE + HEAD)[1] * 1024 == HEAD,
              'head outside usable memory')
    check(slots <= 64 and (slots == 64 or usable == after), 'bad slot count')
    if slots == 0:
        check(first == length == gaps == other == 0, 'missing exclusions')
    else:
        check(BASE <= first < first + length <= BASE + SIZE and
              (first | length) & 4095 == 0 and length <= (WIN_KIB - after) * 1024,
              'bad exclusion')
        check(not head or first >= BASE + HEAD, 'head intersects exclusion')
        check((WIN_KIB - after) * 1024 >= length + (slots - 1) * 4096 and
              BASE + SIZE - first - length >= (slots - 1) * 8192 and
              after * 1024 >= first - BASE + (slots - 1) * 4096, 'impossible exclusion list')
        if slots == 1:
            check(length == (WIN_KIB - after) * 1024, 'single exclusion mismatch')
        if slots < 64:
            check(bounds(bands, first, first + length)[0] == 0, 'exclusion inside a full band')
    if best:
        lower_kib, upper_kib = bounds(bands, best, best + SIZE)
        check(best >= BASE and best % (32 << 20) == 0x1004000 and best + SIZE < LIMIT
              and HEAD <= best_kib * 1024 <= SIZE and lower_kib <= best_kib <= upper_kib
              and bounds(bands, best, best + HEAD)[1] * 1024 == HEAD,
              'bad selector result')
        if best == BASE:
            check(head and best_kib == usable, 'selector disagrees with v6 head')
    else:
        check(best_kib == 0, 'missing selected address')
    return dict(descriptors=count, low_range=lower, high_range=upper, low_kib=low, high_kib=high,
                v6_head_free=head, v6_usable_kib=usable, v6_gaps_kib=gaps, v6_other_kib=other,
                v6_after_exclusions_kib=after, v6_slots=slots, v6_first_exclusion=[hex(first), hex(length)],
                best_start=hex(best), best_usable_kib=best_kib)


def parse(text):
    check(text.isascii() and len(text) <= 2048, 'expected an ASCII report')
    text = text.replace('\r\n', '\n')
    check(all(ch == '\n' or ' ' <= ch <= '~' for ch in text), 'unexpected control character')
    rows = text.splitlines()
    check(len(rows) in (12, 20) and all(0 < len(r) <= 40 for r in rows)
          and rows[0] == TITLE and rows[-2] == 'SNAPSHOT ONLY / NO XNU', 'wrong or incomplete report')
    crc, = group(rows[-1], r'CRC32 ([0-9A-F]{8}) / MENU IN 45 S')
    calculated = zlib.crc32(('\n'.join(rows[:-1]) + '\n').encode('ascii'))
    check(crc == f'{calculated:08X}', f'CRC32 mismatch, transcription gives {calculated:08X}')
    el, midr = group(rows[1], r'EL([123]) MIDR ([0-9A-F]{8})')
    reg = {key: group(row, key + r' ([0-9A-F]{16})')[0]
           for row, key in zip(rows[2:5], ('ISAR1', 'ISAR2', 'MMFR0'))}
    a, g = group(rows[5], f'PAUTH ADDR {FLAGS} GENERIC {FLAGS}')
    p4, p16 = group(rows[6], f'PAGE 4K {FLAGS} 16K {FLAGS}')
    check(features(*(int(v, 16) for v in reg.values())) == (a, g, p4, p16),
          'CPU feature fields inconsistent with registers')
    freq = int(group(rows[7], r'COUNTER (\d+) HZ')[0])
    check(0 <= freq < 1 << 32, 'unexpected CNTFRQ')
    return dict(crc32=crc, el=int(el), midr=midr, registers=reg, counter_hz=freq, address=a,
                generic=g, page4k=p4, page16k=p16, memory=memory(rows[8:-2]),
                scope='EFI boot CPU and one pre-boot map', native_boot_confirmed=False)


def cpu_assessment(result):
    """Negative evidence is decisive. A single snapshot cannot confer readiness."""
    fields = ('address', 'generic', 'page4k')
    missing = [name for name in fields if result[name] == 'NO']
    unknown = [name for name in fields if result[name] == '?']
    return dict(boot_cpu='unsupported' if missing else 'unverified',
                missing=missing, unknown=unknown, other_cores_checked=False,
                el0_el1_execution_checked=False, eligible_for_native_boot=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('screen', type=Path)
    parser.add_argument('--assess', action='store_true', help='also report native boot prerequisites')
    args = parser.parse_args()
    try:
        with args.screen.open('rb') as source:
            result = parse(source.read(2049).decode('ascii'))
        if args.assess:
            result['native_requirements'] = cpu_assessment(result)
        print(json.dumps(result, indent=2))
    except (ValueError, OSError) as exc:
        parser.exit(1, f'FAIL: {exc}\n')


if __name__ == '__main__':
    main()
