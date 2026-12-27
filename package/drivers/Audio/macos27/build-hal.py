#!/usr/bin/env python3
"""Audit dagu's audio ABI or build an experimental macOS HAL in a local directory.

Never installs or loads a plug-in, launches CoreAudio, or enables a board driver.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import shutil
import struct
import subprocess
import sys
import tempfile
import tomllib


AUDIO = Path(__file__).resolve().parents[1]
DEVICE = AUDIO.parents[2]
OUTPUT = DEVICE / 'build/dagu-audio/macos27/DaguAudio.driver'
SOURCE = AUDIO / 'userland/DaguAudioPlugIn.c'
COMMON = DEVICE / 'package/core/Common'
INCLUDES = [f'-I{COMMON}', f'-I{AUDIO / "board"}', f'-I{AUDIO / "dsp"}']
WARNINGS = ['-Wall', '-Wextra', '-Werror', '-Wno-deprecated-declarations']
FRAMEWORKS = ['-framework', 'CoreFoundation', '-framework', 'CoreAudio', '-framework', 'IOKit']
TARGET = 'arm64e-apple-macos27.0'
LABEL = 'org.unixnu.dagu.audio'
FACTORY = 'D8A6C3E4-5B27-4F19-9C8A-71F2B0E4D6A3'
TYPE = '443ABAB8-E7B3-491A-B985-BEB9187030DB'
INFO = Path('Contents/Info.plist')
EXE = Path('Contents/MacOS/DaguAudio')
CONTRACT = {
    'ABI_MAGIC': 0x55414744, 'ABI_VERSION': 2, 'SAMPLE_RATE': 48000,
    'OUT_CHANNELS': 4, 'IN_CHANNELS': 2, 'RING_FRAMES': 65536, 'PERIOD_FRAMES': 480,
    'CONTROL_BYTES': 4096, 'DIAG_OFFSET': 2048, 'TRACE_OFFSET': 2560,
    'MEM_CONTROL': 0, 'MEM_OUT_RING': 1, 'MEM_IN_RING': 2,
    'SEL_START_OUT': 0, 'SEL_STOP_OUT': 1, 'SEL_START_IN': 2, 'SEL_STOP_IN': 3,
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def plist():
    obj = plistlib.loads((AUDIO / 'userland/Info.plist').read_bytes())
    require(obj['CFBundleIdentifier'] == LABEL and obj['CFBundleExecutable'] == EXE.name
            and obj['CFBundlePackageType'] == 'BNDL' and obj['CFBundleSupportedPlatforms'] == ['iPhoneOS']
            and obj['CFPlugInTypes'] == {TYPE: [FACTORY]}
            and obj['CFPlugInFactories'] == {FACTORY: 'DaguAudio_Create'}, 'unexpected HAL metadata')
    source = SOURCE.read_text(encoding='utf-8')
    require(f'#define DAGU_AUDIO_FACTORY_UUID "{FACTORY}"' in source
            and f'#define kPlugInBundleID "{LABEL}"' in source, 'HAL identity disagrees with Info.plist')
    obj.pop('MinimumOSVersion')
    obj.update(CFBundleSupportedPlatforms=['MacOSX'], LSMinimumSystemVersion='27.0',
               DaguExperimentalOffline=True)
    return obj


def check_macho(data, kind=8, platform=1):
    require(len(data) >= 32, 'missing Mach-O header')
    magic, cpu, subtype, filetype, count, span = struct.unpack_from('<6I', data)
    require((magic, cpu, subtype & 0xffffff, filetype) == (0xfeedfacf, 0x100000c, 2, kind),
            f'expected thin arm64e Mach-O type {kind}')
    pos, end = 32, 32 + span
    require(end <= len(data) and count <= span // 8, 'invalid command span')
    versions = []
    for _ in range(count):
        require(pos + 8 <= end, 'truncated command')
        cmd, size = struct.unpack_from('<II', data, pos)
        require(size >= 8 and size % 8 == 0 and pos + size <= end, 'bad command size')
        if cmd == 0x32:
            require(size >= 24 and size == 24 + 8 * struct.unpack_from('<I', data, pos + 20)[0],
                    'bad LC_BUILD_VERSION')
            versions.append(struct.unpack_from('<II', data, pos + 8))
        pos += size
    require(pos == end and versions == [(platform, 27 << 16)], 'wrong deployment or platform')


def sdk_flags(sdk):
    cmd = ['xcrun', '--sdk', sdk]
    path = subprocess.check_output([*cmd, '--show-sdk-path'], text=True).strip()
    return [*cmd, 'clang', '-isysroot', path]


def audit():
    board = tomllib.loads((DEVICE / 'board.toml').read_text(encoding='utf-8'))
    profile = board['os_overrides']['macos-27.3-26C5035r']
    args = profile['payload']['kernel_args']
    require(not any(a.startswith('dagu-audio') for a in args)
            and 'audio-hal' not in profile.get('hooks', {}).get('enabled', []),
            'macOS audio probe and HAL hook must stay disabled')
    require(sorted(a for a in args if a.startswith(('timebase-hz=', 'timebase-user=')))
            == ['timebase-hz=24000000', 'timebase-user=1'], 'unexpected macOS timebase request')
    plist()
    # Use both real frontends. The header itself also asserts all fixed sizes
    # and offsets; pin the public constants separately from that header.
    checks = ['#include "DaguAudioAbi.h"',
              '#ifndef __cplusplus', '#define static_assert _Static_assert', '#endif',
              'static_assert(!__builtin_strcmp(DAGU_AUDIO_CLASS, "DaguAudio"), "IOService");']
    checks.extend(f'static_assert(DAGU_AUDIO_{key} == {value}u, "{key}");'
                  for key, value in CONTRACT.items())
    with tempfile.TemporaryDirectory() as temp:
        obj = Path(temp) / 'abi.o'
        for sdk, target, lang, mode, platform in [
                ('macosx', TARGET, 'c', ['-std=c11'], 1),
                ('iphoneos', 'arm64e-apple-ios27.0', 'c++',
                 ['-std=c++17', '-mkernel', '-fno-rtti', '-fno-exceptions'], 2)]:
            if sys.platform == 'darwin':
                cc = sdk_flags(sdk)
            else:
                zig = shutil.which(os.environ.get('ZIG', 'zig'))
                require(zig, 'Set ZIG to a Zig installation with bundled Clang headers')
                cc = [zig, 'clang', '-isystem', Path(zig).resolve().parent / 'lib/include']
            subprocess.run([*cc, '-target', target, '-ffreestanding', *mode, *INCLUDES,
                            '-x', lang, '-c', '-', '-o', obj], input='\n'.join(checks), text=True, check=True)
            check_macho(obj.read_bytes(), kind=1, platform=platform)
    return {'experimental': True, 'installed_by_tool': False, 'service': 'DaguAudio',
            'board_probe_requested': False, 'requested_timebase_hz': 24000000,
            'header_targets': [TARGET, 'arm64e-apple-ios27.0'],
            'contract': CONTRACT}


def check_signature(report):
    lines = report.splitlines()
    require('Page size=4096' in lines and f'Identifier={LABEL}' in lines and 'Signature=adhoc' in lines,
            'unexpected signature, identifier or code page size')


def verify(bundle):
    expected = {INFO, EXE, Path('Contents/_CodeSignature/CodeResources')}
    expected.update(parent for p in tuple(expected) for parent in p.parents if parent != Path('.'))
    require(bundle.is_dir() and not bundle.is_symlink(), 'expected local bundle')
    members = list(bundle.rglob('*'))
    require({p.relative_to(bundle) for p in members} == expected
            and all(not p.is_symlink() and (p.is_file() or p.is_dir()) for p in members),
            'unexpected bundle contents')
    require(plistlib.loads((bundle / INFO).read_bytes()) == plist(), 'wrong macOS HAL metadata')
    binary = bundle / EXE
    data = binary.read_bytes()
    check_macho(data)
    subprocess.run(['plutil', '-lint', bundle / INFO], stdout=subprocess.DEVNULL, check=True)
    subprocess.run(['codesign', '--verify', '--strict', bundle], check=True)
    check_signature(subprocess.check_output(['codesign', '--display', '--verbose=4', bundle],
                                            text=True, stderr=subprocess.STDOUT))
    exports = subprocess.check_output(['xcrun', 'nm', '-gU', binary], text=True).split()
    require('_DaguAudio_Create' in exports, 'missing factory export')
    return {'bundle': str(OUTPUT), 'sha256': hashlib.sha256(data).hexdigest(),
            'deployment': 'macOS 27.0', 'signature': 'ad-hoc', 'code_page_bytes': 4096}


def build():
    require(not OUTPUT.exists() and not OUTPUT.is_symlink(), f'preserving {OUTPUT}, use --verify-only')
    require(OUTPUT.parent.resolve() == OUTPUT.parent, 'refusing redirected output directory')
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUTPUT.parent) as temp:
        bundle = Path(temp) / OUTPUT.name
        (bundle / EXE).parent.mkdir(parents=True)
        (bundle / INFO).write_bytes(plistlib.dumps(plist()))
        subprocess.run([*sdk_flags('macosx'), '-target', TARGET, '-std=c11', '-O2', '-g0', *WARNINGS,
                        *INCLUDES, '-bundle', '-fvisibility=hidden', SOURCE, *FRAMEWORKS,
                        '-o', bundle / EXE], check=True)
        subprocess.run(['codesign', '--force', '--sign', '-', '--pagesize', '4096',
                        '--identifier', LABEL, bundle], check=True)
        report = verify(bundle)
        bundle.rename(OUTPUT)
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--audit', action='store_true', help='compile and check the shared ABI, no bundle')
    mode.add_argument('--build', action='store_true')
    mode.add_argument('--verify-only', action='store_true')
    args = parser.parse_args()
    if not args.audit and sys.platform != 'darwin':
        parser.error('HAL linking and signature verification require macOS with Xcode')
    report = audit()
    if not args.audit:
        report.update(build() if args.build else verify(OUTPUT))
    print(json.dumps(report, sort_keys=True))


if __name__ == '__main__':
    main()
