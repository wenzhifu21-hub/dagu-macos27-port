#!/usr/bin/env python3
"""Produce only the early macOS helpers required by the dagu kernel."""
import argparse
import json
import os
import plistlib
from pathlib import Path
import runpy
import struct
import tempfile

from macos27_metal import METAL
from macos27_trust import validate_bundle, verify_owner_files

TRUST = ['StaticTrustCache', 'Cryptex1,SystemTrustCache', 'Cryptex1,AppTrustCache']
EXECUTABLES = {'bootshim/apfs_boot_util', 'bin/unixnu-absentd'}


PLUGIN = 'GPUBundles/NativeAdrenoMetal.bundle/Contents/'
PUBLISH = 'GPUBundles/NativeAdrenoMetal.publish'
DESKTOP = {PUBLISH, PLUGIN+'Info.plist', PLUGIN+'Resources/gpu-build.json',
           PLUGIN+'_CodeSignature/CodeResources', PLUGIN+'MacOS/NativeAdrenoMetal',
           PLUGIN+'MacOS/libvulkan_freedreno.dylib'}


def check_addon(data, metal=False, *, trust_bundle=None):
    hooks = runpy.run_path(str(Path(__file__).with_name('compose-hooks.py')))
    files = hooks['parse_addon'](data)
    hooks['validate_addon'](data, [dict(name=name, mode=mode, body=body) for name, mode, body in files])
    allowed = EXECUTABLES | DESKTOP if metal else EXECUTABLES
    if len(files) != len(allowed) or {name for name, _, _ in files} != allowed:
        raise ValueError('unexpected macOS runtime file set')
    binaries = {name: 2 for name in EXECUTABLES}
    if metal:
        binaries.update({PLUGIN+'MacOS/NativeAdrenoMetal': 8, PLUGIN+'MacOS/libvulkan_freedreno.dylib': 6})
        entries = {n: b for n, _, b in files}
        info = plistlib.loads(entries[PLUGIN+'Info.plist'])
        build_id = json.loads(entries[PLUGIN+'Resources/gpu-build.json'])
        if (info.get('CFBundleIdentifier') != 'org.blu-sharky.NativeAdrenoMetal'
                or info.get('CFBundleExecutable') != 'NativeAdrenoMetal'
                or info.get('NSPrincipalClass') != 'NativeAdrenoMetalDevice'
                or build_id.get('component') != METAL or build_id.get('target') != 'macos27'
                or entries[PUBLISH] != b'1\n'):
            raise ValueError('unexpected macOS Metal bundle metadata')
    for name, mode, body in files:
        if name not in binaries:
            if mode != 0o644:
                raise ValueError('executable runtime data ' + name)
            continue
        if mode != 0o755 or len(body) < 32:
            raise ValueError('expected signed code at ' + name)
        magic, cpu, sub, kind = struct.unpack_from('<4I', body)
        if (magic, cpu, sub & 255, kind) != (0xfeedfacf, 0x0100000c, 2, binaries[name]):
            raise ValueError('unexpected arm64e file type at ' + name)
    if trust_bundle is not None:
        verify_owner_files(files, validate_bundle(trust_bundle, len(binaries)))
    return len(binaries)


def stage_desktop(upstream, work, base, tree):
    # Only take the signed bundle produced by the A650 build, without jobs or applications.
    bundle = tree / 'build/adreno-metal-plugin-macos27/NativeAdrenoMetal.bundle'
    if not bundle.is_dir() or bundle.is_symlink() or any(p.is_symlink() for p in bundle.rglob('*')):
        raise ValueError('missing or linked Metal inputs')
    upstream['run']('codesign', '--verify', '--strict', '--deep', bundle)
    extra = work / 'GPUBundles'
    extra.mkdir()
    (extra / 'NativeAdrenoMetal.publish').write_bytes(b'1\n')
    result = work / 'dagu-desktop.bin'
    upstream['script']('addon-add-dir.py', base, result, 'GPUBundles', extra,
                       'GPUBundles/NativeAdrenoMetal.bundle', bundle)
    return result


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
        desktop = os.environ.get('DAGU_METAL_TREE')
        if desktop:
            addon = stage_desktop(upstream, work, addon, Path(desktop).resolve(strict=True))
        count = check_addon(addon.read_bytes(), metal=bool(desktop))
        hashes = upstream['addon_hashes'](addon, work / 'verified')
        if len(hashes) != count:
            raise ValueError('expected distinct verified code signatures')
        original = work / 'original.bundle'
        script('bundle-ipsw-trust.py', original, *request['trust_modules'])
        trust = work / 'dagu-owner-trust.bundle'
        script('trust-append-module.py', original, trust, *hashes)
        # The new header has one extra offset. Keep the three IPSW modules intact.
        before, after = original.read_bytes(), trust.read_bytes()
        first, last = 20, struct.unpack_from('<I', after, 16)[0]
        if (validate_bundle(after, count) != tuple(sorted(hashes)) or
                struct.unpack_from('<3I', after, 4) != tuple(4+x for x in struct.unpack_from('<3I', before, 4))
                or after[first:last] != before[16:]):
            raise ValueError('runtime trust modules differ from inputs')
        report = dict(data_ramdisk=request['data_ramdisk'], gpu_addon=str(addon.replace(out / addon.name)),
                      trust_cache=str(trust.replace(out / trust.name)))
        (work / 'generated.json').write_text(json.dumps(report, indent=2) + '\n')
        (work / 'generated.json').replace(out / 'generated.json')
    print(f'PASS: three unchanged system trust modules and {count} verified objects')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--request', required=True, type=Path)
    build(json.loads(parser.parse_args().request.read_text()))
