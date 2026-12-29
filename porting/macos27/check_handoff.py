#!/usr/bin/env python3
"""Read back the generated ADT and UEFI payload. Never touches a physical disk."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import struct
import subprocess
import sys
import tempfile
import tomllib

DEVICE = Path(__file__).resolve().parents[2]
UNIXNU = DEVICE.parent / 'UniXNU'
sys.path.insert(0, str(UNIXNU / 'scripts'))
from unixnu import devicetree, payload, ramdisk, runtime
from unixnu.cli import parser, Context
from unixnu.util import sha256_file

MIB = 1 << 20
ROOT = '84581E99-85BE-4957-AC53-2947E887B3E4'


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def unpack_adt(blob):
    require(0 < len(blob) <= 16*MIB, 'invalid ADT size')
    nodes = {}
    cursor = 0

    def parse(parent, depth):
        nonlocal cursor
        require(depth < 32, 'too many nested nodes')
        count, children = struct.unpack_from('<II', blob, cursor)
        cursor += 8
        props = {}
        for _ in range(count):
            raw, length = struct.unpack_from('<32sI', blob, cursor)
            cursor += 36
            label = raw.split(b'\0')[0].decode('ascii')
            require(label and label not in props and cursor + length <= len(blob), 'invalid ADT entry')
            props[label] = blob[cursor:cursor+length]
            cursor += (length + 3) & ~3
        label = props['name'].rstrip(b'\0').decode('ascii')
        path = parent + '/' + label
        require(label and '/' not in label and path not in nodes, 'ambiguous ADT path')
        nodes[path] = props
        for _ in range(children):
            parse(path, depth + 1)
    parse('', 0)
    require(cursor == len(blob), 'ADT length mismatch')
    return nodes


def check_arm_platform(tree):
    """Verify the physical dagu contract. QEMU virt uses a different GIC and PSCI method."""
    # MiCode/kernel_devicetree@67080b597df1100b7813bcfc9cf80aa9bc05766d
    # qcom/kona.dtsi:68-270,344-346,649-656. ArmCpu::mapGic uses 64-bit bus ranges.
    base = '/device-tree'
    psci = tree.get(base + '/psci', {})
    require(psci.get('method') == b'smc\0' and psci.get('compatible') == b'arm,psci-1.0\0',
            'wrong dagu PSCI service or method')
    bus = tree.get(base + '/arm-io', {})
    gic = tree.get(base + '/arm-io/intc', {})
    require(bus.get('ranges') == struct.pack('<3Q', 0, 0x01000000, 0x17000000),
            'unexpected arm-io address translation')
    require(gic.get('compatible') == b'arm,gic-v3\0' and gic.get('interrupt-controller') == b'' and
            gic.get('#interrupt-cells') == struct.pack('<I', 4) and
            gic.get('redistributor-stride') == struct.pack('<Q', 0x20000),
            'wrong GICv3 binding')
    require(gic.get('reg') == struct.pack('<4Q', 0x17a00000 - 0x01000000, 0x10000,
                                          0x17a60000 - 0x01000000, 8 * 0x20000),
            'wrong dagu distributor or redistributor range')
    cpus = base + '/cpus/'
    require({p for p in tree if p.startswith(cpus)} == {cpus + f'cpu{i}' for i in range(8)}, 'CPU nodes')
    for i in range(8):
        cpu = tree[cpus + f'cpu{i}']
        require(cpu.get('reg') == struct.pack('<I', 256*i) and cpu.get('device_type') == b'cpu\0' and
                cpu.get('compatible') == (b'arm,cortex-a55\0' if i < 4 else b'arm,cortex-a77\0') and
                cpu.get('state') == (b'waiting\0' if i else b'running\0') and
                cpu.get('cluster-type') == struct.pack('<I', ord('E' if i < 4 else 'P')) and
                cpu.get('timebase-frequency') == struct.pack('<I', 19200000), f'bad CPU {i}')


def check_adt(blob, args):
    tree = unpack_adt(blob)
    base = '/device-tree'
    chosen = tree[base + '/chosen']
    product = tree[base + '/product']
    require(not {'partially-occluded-display', 'oled-display', 'supports-burnin-mitigation'}.intersection(product) and
            all(product.get(k) == bytes(4) for k in ('artwork-device-subtype', 'has-round-cornered-mac-display')),
            'macOS inherited a MacBook display aperture')
    require(tree[base]['model'] == b'Mac17,11\0', 'wrong OS identity')
    require(b'xiaomi,dagu\0' in tree[base]['compatible'].split(b'\0', 1)[1], 'wrong hardware')
    require(chosen['chip-id'] == struct.pack('<I', 0x6050), 'wrong chip id')
    for key, value in [('dram-base', 0xc0000000), ('dram-size', 7 << 30),
                       ('darwinboot-memory-size', 6 << 30), ('darwinboot-memory-floor', 0xc0000000)]:
        require(chosen[key] == struct.pack('<Q', value), 'wrong ' + key)
    require(chosen['darwinboot-memory-excluded'] == bytes(64*16) and
            'darwinboot-memory-outside' not in chosen and chosen['darwinboot-loader-inputs'] == bytes(64),
            'unsafe dynamic memory settings')
    require(len(chosen['random-seed']) == 256 and any(chosen['random-seed']), 'missing random seed')
    require(chosen['boot-uuid'] == ROOT.encode() + b'\0' and ROOT.encode() in chosen['root-matching'],
            'boot target does not match OS')
    mapping = tree[base + '/chosen/memory-map']
    require(set(mapping) == {'name', 'PackedRAMDisk', 'TrustCache', 'GpuAddon'} and
            all(data == bytes(16) for key, data in mapping.items() if key != 'name'), 'bad loader slots')
    check_arm_platform(tree)
    keys = [arg.partition('=')[0] for arg in args]
    require(len(set(keys)) == len(keys), 'duplicate kernel arguments')
    for value in ('dagu-sensors=4096', 'dagu-epss=0',
                  'dagu-chg=0', 'dagu-battery=1', 'dagu-rtc=1', 'vm_compressor=2', 'materialize-library-apple=0',
                  'window-auto=0', 'memory-outside=0', 'arm64_maxoffset=0x7ffe000000',
                  'timebase-hz=24000000', 'timebase-user=1', 'apfs-boot-shim=1'):
        require(value in args, 'missing ' + value)
    if 'dagu-usb-root' in keys:
        require({'dagu-usb-root=1', 'dagu-usb=1', 'dagu-usb-id=apple'}.issubset(args), 'wrong USB root mode')
    require(not set(keys).intersection({'data-persist', 'data-reset', 'native-ufs-root-noverify'}),
            'unexpected persistent or unverified boot')
    print('PASS ADT and boot arguments:', len(tree), 'nodes,', len(payload.check_args(args)), 'argument bytes')


def extract_ramdisk(boot, packed):
    with boot.open('rb') as src:
        header = src.read(4096)
        require(header[:8] == b'ANDROID!' and struct.unpack_from('<I', header, 40)[0] == 1, 'expected boot v1')
        kernel, _, count = struct.unpack_from('<III', header, 8)
        page = struct.unpack_from('<I', header, 36)[0]
        require(0 < kernel and 0 < count and page == 4096, 'bad boot geometry')
        start = page + (kernel + page - 1) // page * page
        require(start + count <= boot.stat().st_size <= 192*MIB, 'boot exceeds slot or truncated')
        src.seek(start)
        data = src.read(count)
        require(data[:8] == b'UNXNFAT1' and struct.unpack_from('<QII', data, 8) == (224*MIB, MIB, 224),
                'bad compressed FAT geometry')
        end = 24 + 224*8
        for index in range(224):
            offset, size = struct.unpack_from('<II', data, 24 + 8*index)
            require(offset == end and 8 <= size <= count - offset, 'bad chunk placement')
            require(struct.unpack_from('<II', data, offset) == (size - 8, MIB), 'bad UEFI chunk header')
            end = (offset + size + 7) & ~7
        require(end == count, 'trailing compressed data')
        packed.write_bytes(data)


def check_pair(kernel, root_dir):
    sys.path.insert(0, str(DEVICE / 'scripts/dagu'))
    from macos27_fileset import Fileset
    layout = json.loads((root_dir / 'root-report.json').read_text())
    root_file = root_dir / 'unixnu-root.img'

    fs = Fileset(kernel)
    symbols = fs.symbols('com.apple.kernel')
    key = fs.read(symbols['_verified_root_key'], 395)
    require(key[:8] == b'VROOTKEY' and hashlib.sha256(key).hexdigest() == layout['owner_anchor_sha256'],
            'kernel has a different owner anchor')
    from verify_root import verify
    result = verify(root_file, root_dir / 'owner-public.pem', hashlib.sha256(key).hexdigest())
    require(all(result[name] == layout[name] for name in ('sha256', 'image_bytes', 'extents')),
            'root readback mismatch')
    hashes = fs.read(symbols['_dagu_root_sha256'], 96)
    require(hashes == b''.join(bytes.fromhex(r['sha256']) for r in layout['extents'][:3]),
            'kernel pins do not match the root disks')
    if '_dagu_root_signed_headers' in symbols:
        records = fs.read(symbols['_dagu_root_signed_headers'], 3 * 544)
        with root_file.open('rb') as f:
            for i, part in enumerate(result['extents'][3:]):
                f.seek(part['offset'])
                require(records[i*544:(i+1)*544] == f.read(544), 'mismatched signed root header')
        print('PASS all public policy headers match authenticated root bytes')
    elif os.environ.get('DAGU_REQUIRE_ROOT_HEADERS') == '1':
        raise ValueError('missing public headers for local root reconstruction')
    print('PASS same owner anchor and signed volume pins in the FAT kernel and all root policies')


def check_boot(ctx, boot, scratch, transport_only, root_dir):
    packed = scratch / 'packed'
    raw = scratch / 'decoded.img'
    extract_ramdisk(boot, packed)
    ramdisk.decode(packed, raw, DEVICE.parent / 'uefi-dagu', ctx.tree)
    expected = scratch / 'transport.img' if transport_only else payload.paths(ctx)[1]
    require(raw.stat().st_size == 224*MIB and sha256_file(raw) == sha256_file(expected), 'decoded FAT differs')
    print('PASS boot v1, 224 compressed chunks, full FAT readback, total boot bytes:', boot.stat().st_size)
    if transport_only:
        return
    report = json.loads(payload.paths(ctx)[2].read_text())
    parts = {'kernel.macho': 'payload_kernel', 'kernel.macho.trustcache': 'trust_cache',
             'kernel.macho.gpuaddon': 'gpu_addon', 'kernel.macho.adt': 'adt', 'scratch-data.img': 'data_ramdisk'}
    for name, key in parts.items():
        subprocess.run(['mcopy', '-i', raw, '::/EFI/UniXNU/Payloads/' + name, scratch / name], check=True)
        require(sha256_file(scratch / name) == report[key + '_sha256'], 'FAT mismatch: ' + name)
    require((scratch / 'kernel.macho').stat().st_size <= 256*MIB and
            (scratch / 'kernel.macho.trustcache').stat().st_size <= 16*MIB, 'DarwinBoot input limit exceeded')
    # Exercise the loader's own segment, fileset, entry point and VM span checks.
    subprocess.run([sys.executable, Path(__file__).with_name('test_darwinboot_parser.py'),
                    '--candidate', scratch / 'kernel.macho'], check=True)
    subprocess.run(['mcopy', '-i', raw, '::/EFI/UniXNU/unixnu.toml', scratch / 'menu.toml'], check=True)
    menu = tomllib.loads((scratch / 'menu.toml').read_text())
    entry = menu['entry'][0]
    require(menu['boot']['default'] == entry['id'] == 'xnu' and entry['path'] == 'Payloads/kernel.macho'
            and entry['initrd'] == 'Payloads/scratch-data.img' and entry['args'] == report['kernel_args'],
            'unexpected menu selection')
    check_adt((scratch / 'kernel.macho.adt').read_bytes(), entry['args'].split())
    sys.path.insert(0, str(DEVICE / 'scripts/dagu'))
    import macos27_runtime
    args = set(entry['args'].split())
    switches = {'dagu-gpu-start=1', 'dagu-metal=1', 'gpu-addon=1'}
    if os.getenv('DAGU_REQUIRE_USB_ROOT') == '1':
        require('dagu-usb-root=1' in args, 'missing dedicated USB root argument')
    metal = switches.issubset(args)
    if os.getenv('DAGU_METAL_TREE'):
        require(metal, 'missing desktop arguments')
    require(metal or args.isdisjoint(switches), 'incomplete desktop boot switches')
    count = macos27_runtime.check_addon((scratch / 'kernel.macho.gpuaddon').read_bytes(), metal=metal,
                                       trust_bundle=(scratch / 'kernel.macho.trustcache').read_bytes())
    print('PASS DarwinBoot trust cache layout and runtime file list, owner count:', count)
    seed = scratch / 'scratch-data.img'
    logical, _ = runpy.run_path(str(ctx.tree / 'drivers/DarwinBoot/Test/packed_ramdisk.py'))['regions'](seed.read_bytes())
    identity = runtime.seed_uuid(ctx.tree, seed)
    require(logical == 16 << 30 and identity != '00000000-0000-0000-0000-000000000000'
            and identity == ctx.need_config()['XNU_OWNER_DATA_VOLUME_UUID']
            and identity.encode() in (scratch / 'kernel.macho').read_bytes(), 'Data seed and kernel mismatch')
    if root_dir:
        check_pair(scratch / 'kernel.macho', root_dir)
    print('PASS FAT payloads, loader menu, kernel and packed Data identity')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--boot', type=Path)
    p.add_argument('--root-dir', type=Path, help='read back the paired unixnu-root.img and root-report.json')
    p.add_argument('--transport-test', action='store_true')
    args = p.parse_args()
    if args.root_dir and not args.boot:
        p.error('--root-dir needs --boot')
    ctx = Context(parser().parse_args(['build', 'kernel', '--os', 'macos-27', '-D', str(DEVICE),
                                       '--config', str(DEVICE / 'unixnu.gha.toml')]))
    adt = devicetree.generate(devicetree.compile_hardware(ctx), ctx.board, unique_chip_id='12345',
                              data=True, trust=True, addon=True)
    check_adt(adt, ctx.board['payload']['kernel_args'])
    with tempfile.TemporaryDirectory(prefix='dagu-readback-') as tmp:
        scratch = Path(tmp)
        if args.transport_test:
            require(args.boot is None, 'use only one test mode')
            stage = scratch / 'stage'
            stage.mkdir()
            (stage / 'test.adt').write_bytes(adt)
            (stage / 'sample.bin').write_bytes(os.urandom(2*MIB))
            fat = scratch / 'transport.img'
            payload.write_volume(stage, fat, 'TESTONLY', 224)
            args.boot = scratch / 'transport-only.img'
            subprocess.run([sys.executable, UNIXNU / 'unixnu', 'bootimg', '--os', 'macos-27', '-D', DEVICE,
                            '--config', DEVICE / 'unixnu.gha.toml', '--ramdisk', fat, '--output', args.boot],
                           cwd=UNIXNU, check=True)
        if args.boot:
            check_boot(ctx, args.boot, scratch, args.transport_test, args.root_dir)


if __name__ == '__main__':
    main()
