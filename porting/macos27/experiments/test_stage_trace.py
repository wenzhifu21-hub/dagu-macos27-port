#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Offline trace tests. Only the painter redirected to a synthetic array runs."""
from hashlib import sha256
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import stage_trace as trace
import ram_firmware as ram

WORK = HERE.parents[3]
SEC = WORK / 'uefi-dagu/Silicon/Silicium/SiliciumPkg/Sec/Sec.c'
RAM = WORK / 'UniXNU/package/UniXNUPkg' / ram.RAM_C

TYPES = '''
#define STATIC static
#define VOID void
typedef unsigned int UINT32;
typedef __UINTPTR_TYPE__ UINTN;
'''
SYNTHETIC = r'''
int main(void) {
  UINT32 pass, x, y, i, value, expected;
  for (pass = 0; pass < 2; ++pass) {
    for (i = 0; i < 1600U * 2560U + 2U; ++i) image[i] = 0x11223344U;
    for (i = 0; i <= 11U; ++i) DaguTraceStage(i, pass);
    DaguTraceStage(~0U, pass);
    if (image[0] != 0x11223344U || image[1600U * 2560U + 1U] != 0x11223344U) return 1;
    for (y = 0; y < 2560U; ++y) {
      for (x = 0; x < 1600U; ++x) {
        value = image[1U + 1600U*y + x];
        expected = 0x11223344U;
        if (y >= 96U && y < 192U && x >= 320U && x < 1440U) {
          int dx = (int)((x - 320U) % 128U);
          int dy = (int)(y - 96U);
          int d = dx - dy, s = dx + dy - 95;
          if (dx < 96) {
            expected = 0x00FFFFFFU;
            if (pass != 0)
              expected = ((d >= -5 && d <= 5) || (s >= -5 && s <= 5)) ? 0U : 0x00FF0000U;
          }
        }
        if (value != expected) return 2 + (int)pass;
      }
    }
  }
  return 0;
}
'''


class StageTraceTests(unittest.TestCase):
    def test_reject_unknown_sources(self):
        for op in (trace.trace_sec, trace.trace_ram):
            for data in (b'', b'wrong\n', b'line\r\nmixed\n'):
                with self.assertRaises(ValueError):
                    op(data)

    def test_reject_ambiguous_anchor(self):
        data = b'#include "Sec.h"\nstart\nstart\n'
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            trace._overlay(data, sha256(data).hexdigest(), '#include "Sec.h"', [('start', 'stop')])

    @unittest.skipUnless(SEC.is_file() and RAM.is_file(), 'requires adjacent pinned sources for text checks')
    def test_pinned_sources_and_status_order(self):
        sec, raw = SEC.read_bytes(), RAM.read_bytes()
        fixed = ram.fix_chunk_cache(raw)
        with self.assertRaises(ValueError):
            trace.trace_ram(raw)
        for op, data in [(trace.trace_sec, sec), (trace.trace_ram, fixed)]:
            lf = data.replace(b'\r\n', b'\n')
            out = op(lf)
            self.assertEqual(op(lf.replace(b'\n', b'\r\n')), out.replace(b'\n', b'\r\n'))
            self.assertEqual(out.count(trace.PAINTER.encode()), 1)
            with self.assertRaises(ValueError):
                op(out)
            with self.assertRaises(ValueError):
                op(lf + b'\n')
            # Account for both the narrowed SEC clear and the instrumentation.
            restored = out.decode().replace('\n' + trace.PAINTER, '')
            if op is trace.trace_sec:
                clear = '''  if ((FrameBufferRegion.Address == 0x9C000000ULL) &&
      (FrameBufferRegion.Length >= 2560U * 1600U * 4U)) {
    ZeroMem ((VOID *)(UINTN)(0x9C000000ULL + 192U * 1600U * 4U), (2560U - 192U) * 1600U * 4U);
  }'''
                self.assertIn(clear, restored)
                restored = restored.replace(clear, '''  if (FrameBufferRegion.Address != 0 && FrameBufferRegion.Length != 0) {
    ZeroMem ((VOID *)FrameBufferRegion.Address, FrameBufferRegion.Length);
  }''')
            restored = restored.replace('  } else {\n    DaguTraceStage (8U, 1U);\n  }', '  }')
            restored = re.sub(r'(?m)^ +DaguTraceStage \([^\n]*\);\n', '', restored)
            self.assertEqual(restored.encode(), lf)

        s = trace.trace_sec(sec).decode().replace('\r\n', '\n')
        self.assertIn('ArmDisableDataCache ();\n  DaguTraceStage (2U, 0U);', s)
        for call, idx in [('InitializeMemory', 3), ('PlatformPeim', 4)]:
            self.assertIn(f'Status = {call} ();\n  if (EFI_ERROR (Status)) {{\n'
                          f'    DaguTraceStage ({idx}U, 1U);\n    return;\n  }}\n'
                          f'  DaguTraceStage ({idx}U, 0U);', s)
        self.assertEqual(s.count('DaguTraceStage (5U, 1U);'), 2)
        self.assertIn('DaguTraceStage (5U, 0U);\n  Status = LoadDxeCoreFromFv', s)

        r = trace.trace_ram(fixed).decode().replace('\r\n', '\n')
        self.assertIn('DaguTraceStage (6U, 0U);\n  Hob = GetFirstGuidHob', r)
        self.assertIn('DaguTraceStage (7U, 0U);\n  PublishInitrd', r)
        for idx, failures in [(7, 3), (8, 4), (9, 3)]:
            self.assertEqual(r.count(f'DaguTraceStage ({idx}U, 1U);'), failures)
            self.assertEqual(r.count(f'DaguTraceStage ({idx}U, 0U);'), 1)
        seq = ['invalid packed geometry', 'DaguTraceStage (8U, 0U);', 'gBS->LocateProtocol',
               'ReadPackedChunk (0)', 'first packed chunk %r', 'DaguTraceStage (9U, 0U);',
               'gBS->InstallMultipleProtocolInterfaces',
               'DaguTraceStage (10U, EFI_ERROR (Status) ? 1U : 0U);']
        offsets = [r.index(a) for a in seq]
        self.assertEqual(offsets, sorted(offsets))

    def test_synthetic_frame_and_arm64_object(self):
        # Build the real AArch64 code without running it. The host version has
        # no physical pointer, no UEFI service and no barrier instruction.
        zig = shutil.which(os.environ.get('ZIG', 'zig'))
        clang = shutil.which('clang')
        if os.name == 'nt' and not zig:
            self.skipTest('set ZIG to zig.exe for Windows')
        if not zig and not clang:
            self.skipTest('set ZIG or install clang')
        cc = [zig, 'clang'] if zig else [clang]
        flags = ['-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-ffreestanding']
        sim = trace.PAINTER.replace('(volatile UINT32 *)(UINTN)0x9C000000ULL', '&image[1]')
        sim = sim.replace('__asm__ __volatile__ ("dsb sy" ::: "memory");', '')
        self.assertNotIn('0x9C000000', sim)
        self.assertNotIn('__asm__', sim)
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            env = dict(os.environ, TMP=tmp, TEMP=tmp, ZIG_GLOBAL_CACHE_DIR=str(work/'cache'),
                       ZIG_LOCAL_CACHE_DIR=str(work/'local'))

            def run(*args):
                subprocess.run(args, check=True, env=env, cwd=work, timeout=60)

            (work/'arm.c').write_text(TYPES + trace.PAINTER +
                                      '\nvoid probe(UINT32 i, UINT32 f) { DaguTraceStage(i, f); }\n')
            run(*cc, *flags, '-target', 'aarch64-pc-windows-msvc', '-c', 'arm.c', '-o', 'arm.obj')
            self.assertEqual((work/'arm.obj').read_bytes()[:2], b'\x64\xaa')
            (work/'sim.c').write_text(TYPES + 'static volatile UINT32 image[1600*2560+2];\n'
                                      + sim + SYNTHETIC)
            if os.name == 'nt':
                run(*cc, *flags, '-target', 'x86_64-pc-windows-msvc', '-c', 'sim.c', '-o', 'sim.obj')
                run(zig, 'lld-link', '/nologo', '/entry:main', '/nodefaultlib', '/subsystem:console',
                    '/out:sim.exe', 'sim.obj')
            else:
                run(os.environ.get('CC', 'cc'), '-std=c11', '-O2', 'sim.c', '-o', 'sim.exe')
            run(work/'sim.exe')


if __name__ == '__main__':
    unittest.main()
