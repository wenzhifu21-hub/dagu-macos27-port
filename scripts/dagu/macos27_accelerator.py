"""Compile the 26C5035r IOAccelerator adapters and verify them against the prelink."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

from macos27_fileset import Fileset, require
from macos27_display import ABI, assembly


FAMILY = 'com.apple.iokit.IOGraphicsFamily'
BASE = '__ZN13IOAccelerator'


def bindings(plan):
    require(plan['kernelcache_sha256'] == ABI['kernelcache_sha256']
            and plan['collection_slide'] == ABI['collection_slide']
            and plan['base_class'] == 'IOAccelerator' and plan['instance_bytes'] == 136
            and plan['virtual_entries'] == 272 and plan['operational_overrides'] == []
            and plan['metadata_overrides'] == [0, 1, 7] and plan['libkern_entries'] == [16],
            'unsupported IOAccelerator ABI')
    slide = int(plan['collection_slide'], 16)
    return {BASE + suffix: int(raw, 16) + slide for suffix, raw in (
        ('C2EPK11OSMetaClass', plan['protected_compatible_constructor_aliases'][0]),
        ('D2Ev', plan['nondeleting_destructor']), ('10gMetaClassE', plan['metaclass']))}


def verify(image, plan):
    require(image.uuid(FAMILY) == '5594d259fc623f3b8a4fa9ee93c66dc9', 'wrong IOGraphicsFamily')
    symbols = image.symbols(FAMILY)
    for name, va in bindings(plan).items():
        require(symbols.get(name) == va, f'IOGraphicsFamily symbol mismatch: {name}')
        require(image.executable(va) == (not name.endswith('10gMetaClassE')), f'bad mapping: {name}')
    kernel = image.symbols('com.apple.kernel')
    table = symbols['__ZTV13IOAccelerator']
    original = image.slots(table, 272)
    service = image.slots(kernel['__ZTV9IOService'], 272)
    require(image.word(table + 16 + 272*8) == 0 and
            image.read(symbols[BASE + '9MetaClassC1Ev'] + 32, 4) == bytes.fromhex('03118052'),
            'IOAccelerator size or table extent changed')
    overrides = {0: symbols[BASE+'D1Ev'], 1: symbols[BASE+'D0Ev'],
                 7: symbols['__ZNK13IOAccelerator12getMetaClassEv'],
                 16: kernel['__ZN15OSMetaClassBase8DispatchE5IORPC']}
    for index, target in enumerate(original):
        require(target == overrides.get(index, service[index]), f'IOAccelerator slot {index} changed')
        require((image.word(table+16+8*index) >> 32) & 0xffff == int(ABI['slots'][index][1], 16),
                f'IOAccelerator slot {index} diversity changed')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan', required=True, type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--candidate', type=Path)
    mode.add_argument('--out', type=Path)
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text())
    if args.candidate:
        verify(Fileset(args.candidate), plan)
        print('PASS: 26C5035r IOAccelerator, 136 bytes, 272 slots')
        return
    sys.path.insert(0, str(args.plan.resolve().parents[1]))
    from kernel_target import TRIPLE, check_object
    require(os.environ.get('UNIXNU_IPSW_BUILD') == '26C5035r'
            and os.environ.get('UNIXNU_XNU_TARGET') == 'macosx'
            and TRIPLE == 'arm64e-apple-ios27.0', 'invalid 26C5035r kernel target')
    index = ('accel-code.o', 'accel-addresses.o').index(args.out.name)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    source = args.out.with_suffix('.S')
    source.write_text(assembly(bindings(plan))[index])
    subprocess.run(['xcrun', '--sdk', 'iphoneos', 'clang', '-target', TRIPLE,
                    '-c', source, '-o', args.out], check=True)
    check_object(args.out.read_bytes(), args.out.name)


if __name__ == '__main__':
    main()
