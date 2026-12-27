#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Synthetic-only tests. Set ZIG on Windows to include the driver parser comparison."""
import contextlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import dsp_inputs as dsp


HERE = Path(__file__).resolve().parent
PACKAGE = HERE.parents[2] / 'package'
SCM = PACKAGE / 'soc/Qcom/scm'


def fixture(bits=32, *, inline=True, address=0x2000, memory=4096, length=37,
            reloc=True, hash_size=24, count=12, extra=0):
    """The header-only, hash, BSS and program-file entries use indices 0, 1, 2, 11."""
    eh, ph = (52, 32) if bits == 32 else (64, 56)
    header = eh + ph * count + extra
    data = bytearray(header + (hash_size if inline else 0))
    data[:6] = b'\x7fELF' + bytes((1 if bits == 32 else 2, 1))
    struct.pack_into('<I' if bits == 32 else '<Q', data, 28 if bits == 32 else 32, eh)
    struct.pack_into('<HHH', data, 40 if bits == 32 else 52, eh, ph, count)

    def row(i, kind, offset, addr, size, mem, flags):
        at = eh + i * ph
        if bits == 32:
            struct.pack_into('<8I', data, at, kind, offset, 0, addr, size, mem, flags, 0)
        else:
            struct.pack_into('<II6Q', data, at, kind, flags, offset, 0, addr, size, mem, 0)

    row(0, 0, 0, 0, header, 0, 0)
    row(1, 0, header if inline else 0x20000, 0, hash_size, 0, 2 << 24)
    row(2, 1, 0, address - 4096, 0, 4096, 0)
    row(11, 1, 0x80000, address, length, memory, int(reloc) << 27)
    return data


class Inputs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=HERE)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / 'IMAGE'
        self.folder.mkdir()

    def install(self, name='adsp', **kwargs):
        (self.folder / (name + '.MDT')).write_bytes(fixture(**kwargs))
        (self.folder / (name + '.b11')).write_bytes(b'x' * 48)
        if not kwargs.get('inline', True):
            (self.folder / (name + '.B01')).write_bytes(b'h' * 24)

    def test_pair_and_case_insensitive_names(self):
        self.install(extra=32)
        self.install('slpi', bits=64, inline=False)
        result = dsp.inspect(self.root)
        self.assertTrue(result['ok'], result)
        a, s = result['components'].values()
        self.assertEqual(a['required_bytes'], {'adsp.b11': 37})
        self.assertEqual(a['found_bytes'], {'adsp.b11': 48})
        self.assertEqual((a['span_bytes'], a['hash_source']), (8192, 'mdt'))
        self.assertEqual(s['hash_source'], 'slpi.b01')
        self.assertEqual(s['required_bytes'], {'slpi.b01': 24, 'slpi.b11': 37})

    def test_single_component_and_cli(self):
        self.install()
        for options, expected in (([], 1), (['--component', 'adsp'], 0)):
            with contextlib.redirect_stdout(io.StringIO()) as stream:
                code = dsp.main([str(self.folder), *options])
            self.assertEqual(code, expected)
            self.assertEqual(json.loads(stream.getvalue())['ok'], expected == 0)

    def test_missing_and_short_segments_reported_together(self):
        (self.folder / 'adsp.mdt').write_bytes(fixture(inline=False))
        (self.folder / 'adsp.b11').write_bytes(b'x' * 36)
        (self.folder / 'adsp.b0b').write_bytes(b'x' * 99)  # hex is not decimal
        result = dsp.inspect(self.root, 'adsp')['components']['adsp']
        self.assertFalse(result['ok'])
        self.assertEqual(len(result['errors']), 2)
        self.assertIn('missing adsp.b01', result['errors'][0])
        self.assertIn('need 37', result['errors'][1])

    def test_no_cross_partition_mix(self):
        (self.folder / 'slpi.mdt').write_bytes(fixture())
        other = self.root / 'modem_b' / 'image'
        other.mkdir(parents=True)
        (other / 'slpi.b11').write_bytes(bytes(37))
        self.assertFalse(dsp.inspect(self.folder, 'slpi')['ok'])

    def test_truncated_inline_cannot_use_sidecar(self):
        self.install()
        (self.folder / 'adsp.MDT').write_bytes(fixture()[:-1])
        (self.folder / 'adsp.b01').write_bytes(bytes(24))
        err = dsp.inspect(self.root, 'adsp')['components']['adsp']['errors']
        self.assertIn('truncated inline', err[0])

    def test_bad_headers(self):
        cases = [fixture(count=65), fixture(memory=1), fixture(hash_size=0), fixture()[:72],
                 fixture(bits=64, address=2**64 - 64), fixture(address=2**32 - 64),
                 fixture(bits=64, address=2**64 - 4100, memory=4095)]
        for pos, fmt, value in ((0, 'B', 1), (4, 'B', 0), (5, 'B', 2), (28, 'I', 1),
                                (42, 'H', 31), (44, 'H', 0), (52+16, 'I', 2000),
                                (52+32+24, 'I', 0)):
            blob = fixture()
            struct.pack_into('<' + fmt, blob, pos, value)
            cases.append(blob)
        no_load = fixture()
        for i in (2, 11):
            struct.pack_into('<I', no_load, 52 + 32*i, 0)
        cases.append(no_load)
        for index, blob in enumerate(cases):
            with self.subTest(index=index), self.assertRaises(ValueError):
                dsp.parse_mdt(blob, 'adsp')

    def test_mdt_and_metadata_caps(self):
        blob = fixture()
        blob += bytes(32768 - len(blob))
        self.assertEqual(dsp.parse_mdt(blob, 'adsp')['mdt_bytes'], 32768)
        blob += b'\0'
        with self.assertRaises(ValueError):
            dsp.parse_mdt(blob, 'adsp')
        self.assertEqual(dsp.parse_mdt(blob, 'slpi')['mdt_bytes'], 32769)
        with self.assertRaises(ValueError):
            dsp.parse_mdt(blob + bytes(32768), 'slpi')
        with self.assertRaisesRegex(ValueError, 'metadata'):
            dsp.parse_mdt(fixture(inline=False, hash_size=65536), 'adsp')

    def test_carveouts(self):
        for name, (base, capacity, _) in dsp.PROFILES.items():
            fits = fixture(address=base+4096, memory=capacity-4096, reloc=False)
            self.assertEqual(dsp.parse_mdt(fits, name)['span_bytes'], capacity)
            for blob in (fixture(address=base, reloc=False), fixture(memory=capacity-4095)):
                with self.assertRaisesRegex(ValueError, 'memory reservation'):
                    dsp.parse_mdt(blob, name)

    def test_reject_simulated_hard_links(self):
        self.install()
        # Some workspaces cannot create a real hard link. Simulate only its
        # link count and retain the production file checks and opener.
        from serve_usb_root import boot
        original = boot.file_info

        def linked(path, limit):
            path, info = original(path, limit)
            if path.suffix == '.b11':
                fields = list(info)
                fields[3] = 2  # st_nlink
                info = os.stat_result(fields)
            return path, info

        with patch.object(boot, 'file_info', linked):
            errors = dsp.inspect(self.root, 'adsp')['components']['adsp']['errors']
        self.assertIn('linked input refused', errors[0])

    def test_reject_directory_instead_of_piece(self):
        (self.folder / 'adsp.mdt').write_bytes(fixture())
        (self.folder / 'adsp.b11').mkdir()
        self.assertFalse(dsp.inspect(self.root, 'adsp')['ok'])

    def test_nonlocal_input(self):
        with self.assertRaises(ValueError):
            dsp.inspect(Path(r'\\server\share\image'))

    def test_driver_definitions(self):
        paths = ('drivers/Audio/board/DaguAudioBoard.h', 'drivers/Audio/dsp/DaguAdspLoad.h',
                 'drivers/Sensors/qcom/slpi/DaguSlpiCore.h', 'soc/Qcom/scm/QcomMdt.h')
        text = '\n'.join((PACKAGE / path).read_text(encoding='utf8') for path in paths)
        for name, values in dsp.PROFILES.items():
            for key, value in zip(('CARVEOUT_PHYS', 'CARVEOUT_SIZE', 'MDT_BYTES', 'META_MAX'),
                                  (*values, dsp.META_MAX)):
                match = re.search(r'#define\s+DAGU_' + name.upper() + '_' + key + r'\s+(0x[\da-fA-F]+)', text)
                self.assertEqual(int(match[1], 16), value)
        self.assertRegex(text, rf'#define QCOM_MDT_MAX_SEGMENTS\s+{dsp.MAX_HEADERS}u')

    def test_production_parser(self):
        """Only synthetic byte arrays are passed to the real, pure C metadata parser."""
        zig = shutil.which(os.environ.get('ZIG', 'zig'))
        if os.name == 'nt' and not zig:
            self.skipTest('set ZIG or install zig.exe to compare with QcomMdt.c')
        work = self.root
        cases = [fixture(), fixture(64, inline=False, extra=12), fixture(count=64),
                 fixture(address=0x8bb01000, reloc=False), fixture(reloc=False),
                 fixture(count=65), fixture(memory=1), fixture()[:88]]
        lines = ['#include "QcomMdt.h"', 'int main(void) { QcomMdtImage m;']
        for n, blob in enumerate(cases):
            try:
                report = dsp.parse_mdt(blob, 'adsp')
            except ValueError:
                report = None
            lines += ['{ static const unsigned char data[] = {' + ','.join(map(str, blob)) + '};',
                      'int ok = qcom_mdt_parse_buffer(&m, data, sizeof data) == 0 &&',
                      '         qcom_mdt_check_carveout(&m, 0x8bb00000u, 0x02500000u) == 0;',
                      f'if (ok != {int(report is not None)}) return {n+1};']
            if report:
                lines += [f'if (m.header_size != {report["header_bytes"]} ||',
                          f'    m.reloc_span != {report["span_bytes"]} ||',
                          f'    qcom_mdt_metadata_size(&m) != {report["metadata_bytes"]} ||',
                          f'    !m.segment[11].loadable || m.segment[11].file_size != 37) return {n+20};']
            lines.append('}')
        source = work / 'compare.c'
        source.write_text('\n'.join(lines + ['return 0; }']), encoding='ascii')
        flags = ['-Wall', '-Wextra', '-Werror', '-std=c11', '-I', SCM, '-I', PACKAGE / 'core/Common']
        env = dict(os.environ, TEMP=str(work), TMP=str(work), ZIG_LOCAL_CACHE_DIR=str(work / 'local'),
                   ZIG_GLOBAL_CACHE_DIR=str(work / 'global'))
        exe = work / 'compare.exe'

        def run(*args):
            subprocess.run(args, check=True, cwd=work, env=env)

        if os.name == 'nt':
            from run_windows_drivers import windows_sdk
            includes, libraries = windows_sdk()
            env['LIB'] = os.pathsep.join(map(str, libraries))
            for path in (Path(zig).resolve().parent / 'lib/include', *includes):
                flags += ['-isystem', path]
            for src in (source, SCM / 'QcomMdt.c'):
                run(zig, 'clang', '-target', 'x86_64-pc-windows-msvc', '-nostdinc', *flags,
                    '-c', src, '-o', src.stem + '.obj')
            run(zig, 'lld-link', '/NOLOGO', '/SUBSYSTEM:CONSOLE', '/DEFAULTLIB:libcmt.lib',
                '/DEFAULTLIB:libvcruntime.lib', '/DEFAULTLIB:libucrt.lib', '/DEFAULTLIB:kernel32.lib',
                'QcomMdt.obj', 'compare.obj', '/OUT:' + str(exe))
        else:
            run(os.environ.get('CC', 'cc'), *flags, source, SCM / 'QcomMdt.c', '-o', exe)
        run(exe)


if __name__ == '__main__':
    unittest.main()
