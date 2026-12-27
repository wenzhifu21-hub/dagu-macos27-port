#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Compile UniXNU's VerifiedRoot into UfsDisk with a separately supplied public owner anchor."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import tomllib
import uuid


def pin_header(profile, env):
    if profile['ipsw']['build'] != '26C5035r' or env.get('UNIXNU_IPSW_BUILD') != '26C5035r':
        raise ValueError('Verified UFS requires 26C5035r')
    result = ['#pragma once', '#ifdef __cplusplus', 'extern "C" {', '#endif']
    for key, var, size in [('image_sha256', 'SHA256', 32), ('volume_uuid', 'UUID', 16)]:
        declaration = f'const unsigned char dagu_root_{var.lower()}[3][{size}]'
        result.extend(['extern ' + declaration + ';', '#ifdef DAGU_DEFINE_PINS', declaration + ' = {'])
        for name in ('OS', 'SystemOS', 'App'):
            raw = profile['root'][name.lower() + '_' + key]
            if raw != env.get('UNIXNU_ROOT_' + name.upper() + '_' + var):
                raise ValueError(f'wrong {name} {key}')
            data = bytes.fromhex(raw) if size == 32 else uuid.UUID(raw).bytes
            if len(data) != size:
                raise ValueError('invalid pin size')
            result.append('    {' + ','.join(str(n) for n in data) + '},')
        result.extend(['};', '#endif'])
    result.extend(['#ifdef __cplusplus', '}', '#endif'])
    return '\n'.join(result) + '\n'


def public_anchor(kit, path):
    if not path.is_file() or path.stat().st_size > 4096 or not path.read_bytes().startswith(b'-----BEGIN PUBLIC KEY-----'):
        raise ValueError('set DAGU_ROOT_PUBLIC_PEM to the installation owner-public.pem')
    return runpy.run_path(str(kit / 'tools/manifest.py'))['public_anchor'](path)


def compile_c(recipe, source, dest, include):
    args = iter(recipe['arguments'])
    command = []
    for arg in args:
        if arg == recipe['file']:
            command.append(str(source))
        elif arg in ('-o', '-MF', '-MT', '-MJ', '-MQ'):
            next(args)
        elif arg == '-Xclang':
            option = next(args)
            if not option.startswith('-W'):
                command.extend((arg, option))
        elif arg not in ('-MD', '-MP') and not arg.startswith('-W'):
            command.append(arg)
    if command.count(str(source)) != 1:
        raise ValueError('invalid XNU compile recipe')
    command.extend(['-I', str(include), '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter',
                    '-Wno-deprecated-declarations', '-o', str(dest)])
    subprocess.run(command, cwd=recipe['directory'], check=True)


def main():
    if os.environ.get('UNIXNU_XNU_TARGET') != 'macosx':
        raise SystemExit('dagu-root is for the macOS profile only')
    tree = Path.cwd()
    kit = tree / 'kits/VerifiedRoot'
    profile = tomllib.loads(Path(os.environ['UNIXNU_OS_PROFILE']).read_text(encoding='utf8'))
    key = public_anchor(kit, Path(os.environ.get('DAGU_ROOT_PUBLIC_PEM', '')))
    output = tree / 'build/dagu/obj/VerifiedRoot'
    output.mkdir(parents=True, exist_ok=True)
    (output / 'dagu_root_pins.h').write_text(pin_header(profile, os.environ))
    source = output / 'root_anchor.c'
    source.write_text('#define DAGU_DEFINE_PINS 1\n#include "dagu_root_pins.h"\n#include "verified_root.h"\nconst uint8_t verified_root_key[VR_KEY_BYTES] = {'
                      + ','.join(str(n) for n in key) + '};\n')
    obj = tree / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT/bsd_init.o.json'
    recipe = json.loads(obj.read_text().strip().rstrip(','))
    for src in (kit / 'src/verified_root.c', kit / 'adapters/xnu_crypto.c', source):
        compile_c(recipe, src, output / (src.stem + '.o'), kit / 'include')
    print('VerifiedRoot: three volume pins, public anchor SHA-256', hashlib.sha256(key).hexdigest())


if __name__ == '__main__':
    main()
