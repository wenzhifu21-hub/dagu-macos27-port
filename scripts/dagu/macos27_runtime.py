#!/usr/bin/env python3
"""Produce only the early macOS helpers required by the dagu kernel."""
import argparse
import json
from pathlib import Path
import runpy
import struct
import tempfile

TRUST = ['StaticTrustCache', 'Cryptex1,SystemTrustCache', 'Cryptex1,AppTrustCache']
EXECUTABLES = {'bootshim/apfs_boot_util', 'bin/unixnu-absentd'}


def check_addon(data):
    hooks = runpy.run_path(str(Path(__file__).with_name('compose-hooks.py')))
    files = hooks['parse_addon'](data)
    hooks['validate_addon'](data, [dict(name=name, mode=mode, body=body) for name, mode, body in files])
    if len(files) != 2 or {name for name, _, _ in files} != EXECUTABLES:
        raise ValueError('macOS needs exactly the APFS shim and absentd')
    for name, mode, body in files:
        if mode != 0o755 or len(body) < 32:
            raise ValueError('expected a signed executable at ' + name)
        magic, cpu, sub, kind = struct.unpack_from('<4I', body)
        if (magic, cpu, sub & 255, kind) != (0xfeedfacf, 0x0100000c, 2, 2):
            raise ValueError('expected an arm64e executable at ' + name)


def validate(request):
    if (request.get('target'), request.get('build'), request.get('page_size')) != ('macos27', '26C5035r', 4096):
        raise ValueError('wrong target, build or page size')
    if (request.get('boot_shims') is not True or request.get('gpu_addon_enabled') is not False
            or any(request.get(key) for key in ('gpu_addon', 'skip_setup', 'trust_cache', 'wifi_tool',
                                                'bluetooth_tool', 'appsync', 'firmware_tools', 'apple_auth_compat'))):
        raise ValueError('unexpected external service or runtime override')
    if (request.get('trust_components') != TRUST or len(set(request.get('trust_modules', []))) != 3
            or not all(Path(item).is_file() for item in request['trust_modules'])):
        raise ValueError('expected original OS, SystemOS and App trust modules')
    if not Path(request['data_ramdisk']).is_file():
        raise ValueError('missing prepared Data seed')


def build(request):
    validate(request)
    out = Path(request['output']).resolve(strict=True)
    upstream = runpy.run_path(str(Path(request['tree']) / 'scripts/build-boot-runtime.py'))
    script = upstream['script']
    with tempfile.TemporaryDirectory(prefix='dagu-helpers-', dir=out) as tmp:
        work = Path(tmp)
        shim = upstream['build_boot_shims'](work, pagesize=4096)
        absent = work / 'absent'
        script('absent-service/build.py', absent, 'macos27', '--pagesize', '4096')
        addon = work / 'dagu-helpers.bin'
        script('addon-add-dir.py', shim, addon, 'bin', absent / 'bin')
        check_addon(addon.read_bytes())
        hashes = upstream['addon_hashes'](addon, work / 'verified')
        if len(hashes) != 2:
            raise ValueError('expected two distinct verified helper signatures')
        original = work / 'original.bundle'
        script('bundle-ipsw-trust.py', original, *request['trust_modules'])
        trust = work / 'dagu-owner-trust.bundle'
        script('trust-append-module.py', original, trust, *hashes)
        # The new header has one extra offset. Keep the three IPSW modules intact.
        before, after = original.read_bytes(), trust.read_bytes()
        count, first, second, third, last = struct.unpack_from('<5I', after)
        if (count != 4 or (first, second, third) != tuple(4+x for x in struct.unpack_from('<3I', before, 4))
                or after[first:last] != before[16:] or len(after) - last != 72
                or struct.unpack_from('<I', after, last)[0] != 2
                or struct.unpack_from('<I', after, last+20)[0] != 2
                or after[last+24:] != b''.join(bytes.fromhex(h) + bytes([2, 0, 0, 0]) for h in sorted(hashes))):
            raise ValueError('runtime trust modules differ from inputs')
        report = dict(data_ramdisk=request['data_ramdisk'], gpu_addon=str(addon.replace(out / addon.name)),
                      trust_cache=str(trust.replace(out / trust.name)))
        (work / 'generated.json').write_text(json.dumps(report, indent=2) + '\n')
        (work / 'generated.json').replace(out / 'generated.json')
    print('PASS: original three trust modules and only two signed boot helpers')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--request', required=True, type=Path)
    build(json.loads(parser.parse_args().request.read_text()))
