#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Rehearse adding the disabled Wi-Fi client to a dagu 26C5035r runtime on macOS.

The only persistent output is a JSON report on stdout. Never install a job,
write trust or boot inputs, launch the client, or open a device.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import plistlib
import runpy
import struct
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
DEVICE = HERE.parents[2]
sys.path[:0] = [str(HERE.parent), str(DEVICE / 'scripts/dagu')]
import macos27_runtime as runtime
from windows_boot import MIB, check_addon_bounds, read_file, require

WIFI = runpy.run_path(str(DEVICE / 'package/drivers/Wifi/macos27/build-addon.py'))
CLIENT, CODEC = WIFI['CLIENT'], WIFI['CODEC']
HEADER = struct.Struct('<8sIIQ')
LIMIT = 64 * MIB


def digest(data):
    return hashlib.sha256(data).hexdigest()


def rows(data):
    require(len(data) <= LIMIT, 'addon exceeds DarwinBoot transport limit')
    check_addon_bounds(data)
    return CODEC['parse_addon'](data)


def check_wifi(files):
    require([(name, mode) for name, mode, _ in files] == list(WIFI['FILES']),
            'expected exactly the three Wi-Fi files in build-addon order and modes')
    binary, settings, job = [body for _, _, body in files]
    CLIENT['check_macho'](binary)
    require(struct.unpack_from('<I', binary, 8)[0] & 0xffffff == 2, 'expected arm64e')
    require(settings == b'ap_scan=1\n', 'Wi-Fi configuration must contain only ap_scan=1')
    # Compare the entire serialized plist. This also rejects added fields,
    # duplicate keys and integers in place of launchd boolean values.
    spec = CLIENT['daemon']()
    require(spec['Disabled'] is True and spec['RunAtLoad'] is False
            and job == plistlib.dumps(spec), 'expected the disabled offline Wi-Fi job')


def merge(base, wifi, metal=False):
    """Structural checks only. The CLI separately verifies the real signatures."""
    original, extra = rows(base), rows(wifi)
    require(not {r[0] for r in original}.intersection(r[0] for r in extra),
            'Wi-Fi entry conflicts with an existing runtime file')
    count = runtime.check_addon(base, metal=metal)
    check_wifi(extra)
    # Keep each compressed entry intact, including its padding and order.
    size = len(base) + len(wifi) - HEADER.size
    require(size <= LIMIT, 'merged addon exceeds transport limit')
    head = HEADER.pack(b'NGPUADD2', len(original) + len(extra), 0, size)
    merged = head + base[HEADER.size:] + wifi[HEADER.size:]
    require(rows(merged) == original + extra, 'merged addon changed a file, mode or order')
    return merged, count


def read_runtime(directory, metal):
    require(directory.is_dir() and not directory.is_symlink(), 'expected local runtime directory')
    directory = directory.resolve(strict=True)
    inputs = json.loads(read_file(directory / 'inputs.json', MIB))['inputs']

    def load(key, name, limit):
        # Never follow paths supplied by a manifest outside this runtime.
        path = directory / name
        record = inputs[key]
        require(directory / record['path'] == path, 'unexpected runtime path for ' + key)
        body = read_file(path, limit)
        require(digest(body) == record['sha256'], 'runtime SHA-256 mismatch for ' + key)
        return body

    name = 'dagu-desktop.bin' if metal else 'dagu-helpers.bin'
    return load('gpu_addon', name, LIMIT), load('trust_cache', 'dagu-owner-trust.bundle', 16*MIB)


def check_signatures(owners, client, verified):
    require(client not in owners and sorted(verified) == sorted((*owners, client)),
            'expected the original owner CDHashes plus one distinct verified Wi-Fi client')


def verify_macos(merged, owners, metal):
    """Check only the exact bytes accepted by merge(), in a disposable tree."""
    upstream = runpy.run_path(str(DEVICE.parent / 'UniXNU/scripts/build-boot-runtime.py'))
    with tempfile.TemporaryDirectory(prefix='dagu-wifi-experiment-') as tmp:
        work = Path(tmp).resolve()
        addon, extracted = work / 'experiment.bin', work / 'verified'
        addon.write_bytes(merged)
        require(read_file(addon, LIMIT) == merged, 'temporary merged addon changed')
        # The production helper runs codesign --verify --strict for every
        # extracted Mach-O. Check the enclosing Metal bundle as well.
        verified = upstream['addon_hashes'](addon, extracted)
        if metal:
            bundle = (extracted / runtime.PLUGIN).parent
            upstream['run']('codesign', '--verify', '--strict', '--deep', bundle)
        client = extracted / CLIENT['PROGRAM']
        details = subprocess.check_output(['codesign', '--display', '--verbose=4', client],
                                          stderr=subprocess.STDOUT, text=True).splitlines()
        require('Page size=4096' in details and 'Identifier=' + CLIENT['LABEL'] in details
                and 'Signature=adhoc' in details, 'unexpected Wi-Fi signature metadata')
        check_signatures(owners, CODEC['codesign_cdhash'](client), verified)
        require(read_file(addon, LIMIT) == merged, 'addon changed during verification')
    return len(verified)


def rehearse(directory, metal=False):
    require(sys.platform == 'darwin', 'real runtime verification requires macOS and Xcode')
    base, trust = read_runtime(directory, metal)
    wifi = read_file(WIFI['OUTPUT'], LIMIT)
    # pack() verifies the local staging tree, sheng symbols and signature.
    require(WIFI['pack'](WIFI['ROOT']) == wifi, 'wifi-only.bin differs from verified staging')
    merged, count = merge(base, wifi, metal)
    owners = runtime.validate_bundle(trust, count)
    verified = verify_macos(merged, owners, metal)
    return dict(build='26C5035r', profile='metal' if metal else 'diagnostic',
                base_sha256=digest(base), wifi_sha256=digest(wifi), merged_sha256=digest(merged),
                merged_bytes=len(merged), merged_files=HEADER.unpack_from(merged)[1],
                verified_executables=verified, disabled=True, installed=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime-dir', required=True, type=Path, help='existing macOS runtime with inputs.json')
    parser.add_argument('--metal', action='store_true', help='require the Metal desktop base instead of diagnostics')
    args = parser.parse_args()
    try:
        print(json.dumps(rehearse(args.runtime_dir, args.metal), sort_keys=True))
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f'Wi-Fi rehearsal failed: {exc}\n')
