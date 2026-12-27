#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Synthetic host-only tests. No Apple binaries, active jobs or signing keys."""
import json
from pathlib import Path
import plistlib
import struct
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wifi_runtime as exp

C, R = exp.CLIENT, exp.runtime


def executable(kind=2, subtype=2, platform=1):
    header = struct.pack('<8I', 0xfeedfacf, 0x100000c, subtype, kind, 1, 24, 0, 0)
    return header + struct.pack('<6I', 0x32, 24, platform, 27 << 16, 0, 0)


def base(metal=False):
    files = [(name, 0o755, executable()) for name in sorted(R.EXECUTABLES)]
    if metal:
        p = R.PLUGIN
        files += [
            (R.PUBLISH, 0o644, b'1\n'),
            (p + 'Info.plist', 0o644, plistlib.dumps(dict(
                CFBundleIdentifier='org.blu-sharky.NativeAdrenoMetal',
                CFBundleExecutable='NativeAdrenoMetal', NSPrincipalClass='NativeAdrenoMetalDevice'))),
            (p + 'Resources/gpu-build.json', 0o644,
                json.dumps(dict(component=R.METAL, target='macos27')).encode()),
            (p + '_CodeSignature/CodeResources', 0o644, b'fixture'),
            (p + 'MacOS/NativeAdrenoMetal', 0o755, executable(8)),
            (p + 'MacOS/libvulkan_freedreno.dylib', 0o755, executable(6)),
        ]
    return files


def wifi(binary=None, settings=b'ap_scan=1\n', job=None):
    return [(C['PROGRAM'], 0o755, executable() if binary is None else binary),
            (C['CONFIG'], 0o644, settings),
            (C['PLIST'], 0o644, plistlib.dumps(C['daemon']() if job is None else job))]


def encode(files):
    return exp.CODEC['write_addon']([dict(name=n, mode=m, body=b) for n, m, b in files])


class WifiRuntimeTests(unittest.TestCase):
    def test_exact_union_both_profiles(self):
        for metal in (False, True):
            with self.subTest(metal=metal):
                a, b = encode(base(metal)), encode(wifi())
                combined, count = exp.merge(a, b, metal)
                self.assertEqual(count, 4 if metal else 2)
                self.assertEqual(exp.rows(combined), base(metal) + wifi())
                self.assertEqual(combined[24:], a[24:] + b[24:])
                self.assertEqual(exp.merge(a, b, metal)[0], combined)
                with self.assertRaises(ValueError):
                    R.check_addon(combined, metal=metal)  # Production remains closed.
                with self.assertRaises(ValueError):
                    exp.merge(a, b, not metal)

    def test_no_extras_overwrites_or_reordering(self):
        for files in [wifi()[:-1], wifi()[::-1], wifi() + wifi()[:1],
                      wifi() + [('firmware/wlan.bin', 0o644, b'x')],
                      wifi() + [('Library/LaunchDaemons/other.plist', 0o644, b'x')],
                      wifi() + [('../bad', 0o644, b'x')]]:
            with self.assertRaises(ValueError):
                exp.merge(encode(base()), encode(files))
        with self.assertRaisesRegex(ValueError, 'conflicts'):
            exp.merge(encode(base()), encode(wifi() + base()[:1]))
        with self.assertRaisesRegex(ValueError, 'conflicts'):
            exp.merge(encode(base() + wifi()), encode(wifi()))
        with self.assertRaises(ValueError):
            exp.merge(encode(base() + [('extra', 0o644, b'x')]), encode(wifi()))

    def test_all_modes_and_macho(self):
        for i, (name, mode, body) in enumerate(wifi()):
            files = wifi()
            files[i] = (name, mode ^ 0o111, body)
            with self.subTest(name=name), self.assertRaises(ValueError):
                exp.merge(encode(base()), encode(files))
        for binary in (executable(kind=8), executable(subtype=0), executable(subtype=0x102),
                       executable(platform=2), executable()[:-1], b''):
            with self.assertRaises((ValueError, SystemExit)):
                exp.merge(encode(base()), encode(wifi(binary)))

    def test_disabled_policy_and_no_config_data(self):
        for edit in [dict(Disabled=False), dict(Disabled=1), dict(RunAtLoad=True),
                     dict(KeepAlive=True), dict(UserName='other'), dict(ProgramArguments=['other'])]:
            with self.subTest(edit=edit), self.assertRaisesRegex(ValueError, 'disabled'):
                exp.merge(encode(base()), encode(wifi(job={**C['daemon'](), **edit})))
        for config in (b'ap_scan=0\n', b'ap_scan=1\nnetwork={}\n', b'ap_scan=1\n# extra\n'):
            with self.assertRaisesRegex(ValueError, 'configuration'):
                exp.merge(encode(base()), encode(wifi(settings=config)))

    def test_bounded_decoding(self):
        data = encode(wifi())
        for offset, fmt, val in ((8, 'I', 4097), (12, 'I', 1), (16, 'Q', 24),
                                 (24, 'I', 161), (32, 'Q', 257*exp.MIB), (40, 'Q', 0),
                                 (48 + len(C['PROGRAM']), 'B', 1)):
            changed = bytearray(data)
            struct.pack_into('<' + fmt, changed, offset, val)
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                exp.merge(encode(base()), bytes(changed))
        for changed in (data[:-1], data + b'x', b'bad', data.replace(b'NGPUADD2', b'NGPUADD1')):
            with self.assertRaises(ValueError):
                exp.merge(encode(base()), changed)
        with patch.object(exp, 'LIMIT', max(len(data), len(encode(base())))):
            with self.assertRaisesRegex(ValueError, 'merged addon'):
                exp.merge(encode(base()), data)

    def test_readback_detects_replacement(self):
        altered = base() + wifi(settings=b'ap_scan=0\n')
        with patch.object(exp, 'rows', side_effect=[base(), wifi(), altered]):
            with self.assertRaisesRegex(ValueError, 'changed a file'):
                exp.merge(encode(base()), encode(wifi()))

    def test_runtime_binding(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            addon, trust = root / 'dagu-helpers.bin', root / 'dagu-owner-trust.bundle'
            addon.write_bytes(encode(base()))
            trust.write_bytes(b'public fixture')
            manifest = root / 'inputs.json'
            inputs = {'gpu_addon': dict(path=addon.name, sha256=exp.digest(addon.read_bytes())),
                      'trust_cache': dict(path=str(trust), sha256=exp.digest(trust.read_bytes()))}
            manifest.write_text(json.dumps(dict(inputs=inputs)))
            self.assertEqual(exp.read_runtime(root, False), (addon.read_bytes(), trust.read_bytes()))
            with self.assertRaises(ValueError):
                exp.read_runtime(root, True)
            trust.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                exp.read_runtime(root, False)
            inputs['gpu_addon']['path'] = '../elsewhere.bin'
            manifest.write_text(json.dumps(dict(inputs=inputs)))
            with self.assertRaisesRegex(ValueError, 'path'):
                exp.read_runtime(root, False)

    def test_verified_hash_set_must_match_exactly(self):
        exp.check_signatures(('a', 'b'), 'c', ['c', 'a', 'b'])
        for client, hashes in [('a', ['a', 'b', 'a']), ('c', ['a', 'b']), ('c', ['d', 'b', 'c']),
                               ('c', ['a', 'b', 'c', 'c'])]:
            with self.assertRaises(ValueError):
                exp.check_signatures(('a', 'b'), client, hashes)

    def test_no_non_macos_merge_command(self):
        with patch.object(sys, 'platform', 'win32'), self.assertRaisesRegex(ValueError, 'macOS'):
            exp.rehearse(Path('missing'))

    def test_missing_verified_staging_refuses_to_merge(self):
        with (patch.object(sys, 'platform', 'darwin'),
              patch.object(exp, 'read_runtime', return_value=(b'', b'')),
              patch.object(exp, 'read_file', return_value=encode(wifi())),
              patch.dict(exp.WIFI, pack=Mock(return_value=b'changed')),
              patch.object(exp, 'merge') as merge):
            with self.assertRaisesRegex(ValueError, 'verified staging'):
                exp.rehearse(Path('unused'))
            exp.WIFI['pack'].assert_called_once_with(exp.WIFI['ROOT'])
            merge.assert_not_called()

    def test_mocked_signature_checks_and_cleanup(self):
        merged, _ = exp.merge(encode(base(True)), encode(wifi()), True)
        details = 'Identifier=' + C['LABEL'] + '\nPage size=4096\nSignature=adhoc\n'
        for failure in ('signature', 'metadata', 'none'):
            hashes = Mock(return_value=list('abcde'))
            if failure == 'signature':
                hashes.side_effect = exp.subprocess.CalledProcessError(1, 'codesign')
            run = Mock()
            metadata = details.replace('4096', '16384') if failure == 'metadata' else details
            with (self.subTest(failure=failure),
                  patch.object(exp.runpy, 'run_path', return_value=dict(addon_hashes=hashes, run=run)),
                  patch.object(exp.subprocess, 'check_output', return_value=metadata),
                  patch.dict(exp.CODEC, codesign_cdhash=Mock(return_value='e'))):
                if failure == 'none':
                    self.assertEqual(exp.verify_macos(merged, tuple('abcd'), True), 5)
                else:
                    with self.assertRaises((ValueError, exp.subprocess.CalledProcessError)):
                        exp.verify_macos(merged, tuple('abcd'), True)
                hashes.assert_called_once()
                addon, extracted = hashes.call_args.args
                self.assertFalse(addon.parent.exists())
                if failure != 'signature':
                    run.assert_called_once_with('codesign', '--verify', '--strict', '--deep',
                                                extracted / 'GPUBundles/NativeAdrenoMetal.bundle')


if __name__ == '__main__':
    unittest.main()
