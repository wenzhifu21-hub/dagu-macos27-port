#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Compile an ARM64 object and run only a redirected synthetic framebuffer."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

if __package__:
    from .trace_panel import PANEL
else:
    from trace_panel import PANEL

TYPES = '''
#define STATIC static
#define VOID void
typedef unsigned int UINT32;
typedef __UINTPTR_TYPE__ UINTN;
'''

FRAME = r'''
#define SENTINEL 0x11223344U
#define NPX (1600U * 2560U)
static volatile UINT32 image[NPX + 2U];
static volatile UINT32 writes, barriers, outside;

static volatile UINT32 *Target(UINT32 index) {
  ++writes;
  if (index / 1600U < 1040U || index / 1600U >= 1520U ||
      index % 1600U < 432U || index % 1600U >= 1168U) {
    outside = 1;
    return &image[0];
  }
  return &image[index + 1U];
}
'''

CHECKS = r'''
// Independent segment membership and screen-space oracle. Test every pixel
// inside the panel after every change, including the unlit stroke gaps.
static UINT32 expected(UINT32 code, UINT32 failed, int x, int y) {
  static const char *const lit[] = {
    "abcdef", "bc", "abdeg", "abcdg", "bcfg",
    "acdfg", "acdefg", "abc", "abcdefg", "abcdfg"
  };
  const char *p;
  char bar = 0;
  int right = x >= 800;
  if (x >= 1040 && x < 1152 && y >= 1200 && y < 1312) {
    int d = (x - 1040) - (y - 1200);
    int s = (x - 1040) + (y - 1200) - 111;
    if (failed && ((d >= -10 && d <= 10) || (s >= -10 && s <= 10))) return 0xff0000;
    return 0;
  }
  if (y >= 1472 && y < 1488 && x >= 576 && x < 1024) return 0xffffff;
  x -= right ? 824 : 576;
  if (x >= 24 && x < 176) {
    if (y >= 1072 && y < 1104) bar = 'a';
    if (y >= 1240 && y < 1272) bar = 'g';
    if (y >= 1408 && y < 1440) bar = 'd';
  }
  if ((x >= 0 && x < 32) || (x >= 168 && x < 200)) {
    if (y >= 1108 && y < 1236) bar = x < 32 ? 'f' : 'b';
    if (y >= 1276 && y < 1404) bar = x < 32 ? 'e' : 'c';
  }
  if (bar) {
    for (p = lit[right ? code % 10U : code / 10U]; *p; ++p)
      if (*p == bar) return 0xffffff;
  }
  return 0;
}

static int check(UINT32 code, UINT32 failed, UINT32 limit) {
  int x, y;
  barriers = writes = 0;
  DaguTracePanel(code, failed);
  if (outside || barriers != 1U || writes > limit) return 1;
  for (y = 1040; y < 1520; ++y)
    for (x = 432; x < 1168; ++x)
      if (image[1 + 1600*y + x] != expected(code, failed, x, y)) return 2;
  return 0;
}

int main(void) {
  UINT32 i, x, y;
  for (i = 0; i < NPX + 2U; ++i) image[i] = SENTINEL;
  DaguTracePanel(100U, 1U);
  DaguTracePanel(~0U, 0U);
  if (writes || barriers || outside) return 1;
  if (check(0, 0, 440000)) return 2;
  for (i = 0; i < 100; ++i) {
    if (check(i, 0, 76000)) return 3;
    if (check(i, 0, 0)) return 4;
    if (check(i, 1, 112*112)) return 5;
    if (check(i, ~0U, 0)) return 6;
  }
  // Exercise a changed stroke, SEC-style clear and a solid white splash.
  image[1 + 1072*1600 + 600] = 0;
  if (check(99, 1, 152*32)) return 7;
  for (i = 0; i < 2; ++i) {
    for (y = 1040; y < 1520; ++y)
      for (x = 432; x < 1168; ++x)
        image[1 + 1600*y + x] = i ? 0xffffff : 0;
    if (check(88, 1, 440000)) return 8;
  }
  if (image[0] != SENTINEL || image[NPX + 1U] != SENTINEL) return 9;
  for (y = 0; y < 2560U; ++y)
    for (x = 0; x < 1600U; ++x)
      if ((y < 1040 || y >= 1520 || x < 432 || x >= 1168) &&
          image[1 + 1600*y + x] != SENTINEL) return 10;
  return 0;
}
'''


class PanelTests(unittest.TestCase):
    def setUp(self):
        self.zig = shutil.which(os.environ.get('ZIG', 'zig'))
        clang = shutil.which('clang')
        if not self.zig and (os.name == 'nt' or not clang):
            self.skipTest('set ZIG to zig.exe on Windows or install clang')
        self.cc = [self.zig, 'clang'] if self.zig else [clang]
        self.flags = ['-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
                      '-ffreestanding', '-fno-stack-protector', '-nostdinc']
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = dict(os.environ, TMP=str(self.work), TEMP=str(self.work),
                        ZIG_GLOBAL_CACHE_DIR=str(self.work / 'global'),
                        ZIG_LOCAL_CACHE_DIR=str(self.work / 'local'))

    def invoke(self, *args):
        subprocess.run(args, cwd=self.work, env=self.env, check=True, timeout=60)

    def test_arm64_no_external_symbols(self):
        source = TYPES + PANEL + '\nvoid probe(UINT32 i, UINT32 f) { DaguTracePanel(i, f); }\n'
        (self.work / 'panel.c').write_text(source, encoding='ascii')
        arm = [*self.cc, *self.flags, '-target', 'aarch64-pc-windows-msvc', '-mgeneral-regs-only']
        self.invoke(*arm, '-c', 'panel.c', '-o', 'panel.obj')
        self.assertEqual((self.work / 'panel.obj').read_bytes()[:2], b'\x64\xaa')
        self.invoke(*arm, '-S', 'panel.c', '-o', 'panel.s')
        asm = (self.work / 'panel.s').read_text(encoding='ascii')
        self.assertRegex(asm, r'\bdsb\s+sy\b')
        self.assertNotRegex(asm, r'(?m)^\s*(bl|blr|wfe|wfi)\s')
        if self.zig:
            # Link the target without any libraries. Never execute this file.
            self.invoke(self.zig, 'lld-link', '/nologo', '/machine:arm64', '/nodefaultlib',
                        '/entry:probe', '/subsystem:efi_application', '/out:panel.efi', 'panel.obj')

    def test_simulated_digits_errors_bounds_and_store_counts(self):
        sim = PANEL.replace('(volatile UINT32 *)(UINTN)0x9C000000ULL', '&image[1]')
        sim = sim.replace('__asm__ __volatile__ ("dsb sy" ::: "memory");', '++barriers;')
        # Count just the stores, leaving the actual reads, color selection,
        # address arithmetic and loops in the real painter unchanged.
        sim, sites = re.subn(r'Pixels\[([^\]]+)\](?=\s*=(?!=))', r'(*Target(\1))', sim)
        self.assertEqual(sites, 4)
        self.assertNotIn('0x9C000000', sim)
        self.assertNotIn('__asm__', sim)
        (self.work / 'host.c').write_text(TYPES + FRAME + sim + CHECKS, encoding='ascii')
        if os.name == 'nt':
            self.invoke(*self.cc, *self.flags, '-target', 'x86_64-pc-windows-msvc',
                        '-c', 'host.c', '-o', 'host.obj')
            self.invoke(self.zig, 'lld-link', '/nologo', '/entry:main', '/nodefaultlib',
                        '/subsystem:console', '/out:host.exe', 'host.obj')
        else:
            self.invoke(os.environ.get('CC', 'cc'), '-std=c11', '-O2', 'host.c', '-o', 'host.exe')
        self.invoke(self.work / 'host.exe')


if __name__ == '__main__':
    unittest.main()
