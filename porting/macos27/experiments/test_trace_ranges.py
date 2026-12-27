#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Run the emitted early range checks with synthetic HOB, mailbox and FDT data."""
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import ram_firmware as ram
from experiments.stage_trace import trace_ram
from experiments.trace_ranges import GUARDS, guard_ram

RAM = HERE.parents[3] / 'UniXNU/package/UniXNUPkg' / ram.RAM_C
OUTPUT_SHA256 = 'f151a7f98bc34aaf03bf55fe5dee54f78401a6eb8c6d143fadf9e8d4efee90dc'

# The physical addresses are values only. All UEFI, FDT and magic probes below
# operate on test globals. The real framebuffer painter is never included.
MOCK = r'''
#define STATIC static
#define IN
#define CONST const
#define NULL ((void *)0)
#define DEBUG(x)
typedef void VOID;
typedef unsigned char UINT8;
typedef unsigned int UINT32;
typedef int INT32, BOOLEAN;
typedef unsigned long long UINT64, UINTN;
enum { FALSE = 0, EFI_SUCCESS = 0, PACKED_HEADER_SIZE = 24, RAM_BLOCK_SIZE = 512 };
static UINT64 box[3], first, last, published;
static UINT32 total, stage, sizes, checks, chosen, probes;
static int badHeader, badMagic;
static UINT32 FdtTotalSize(VOID *fdt) { (void)fdt; ++sizes; return total; }
static int FdtCheckHeader(VOID *fdt) { (void)fdt; ++checks; return badHeader; }
static INT32 FdtPathOffset(const VOID *fdt, const char *name) {
  (void)fdt; (void)name; ++chosen; return 1;
}
static const VOID *FdtGetProp(const VOID *fdt, INT32 off, const char *name, INT32 *len) {
  (void)fdt; (void)off; *len = 8;
  return name[13] == 's' ? &first : &last;
}
static UINT64 ReadCells(const VOID *data, UINT32 cells) {
  return cells == 2 ? *(const UINT64 *)data : 0;
}
static int CompareMem(const VOID *p, const char *sig, UINTN len) {
  (void)p; (void)sig; (void)len; ++probes; return badMagic;
}
static void DaguTraceStage(UINT32 n, UINT32 failed) { stage = failed ? n : 0; }
'''

CASES = r'''
int main(void) {
  const UINT64 lo = 0xA0000000ULL, hi = 0xBB000000ULL;
  total = 1024; first = 0xAC000000; last = 0xAFFFF000;
  if (!DaguRamRange(lo, hi-lo) || !DaguRamRange(hi-1, 1) ||
      DaguRamRange(lo, 0) || DaguRamRange(lo-1, 2) ||
      DaguRamRange(hi, 1) || DaguRamRange(lo, ~0ULL)) return 1;
  // Do not even read totalsize until the header fits.
  if (enter(0) || enter(lo-4) || enter(lo+1) || enter(hi-36) ||
      enter(hi) || enter(0x37FFFF000ULL) || enter(~3ULL) ||
      sizes || checks || chosen || probes || stage != 7) return 2;
  if (enter(hi-40) || sizes != 1 || checks || chosen || stage != 7) return 3;
  total = 39;
  if (enter(lo) || sizes != 1 || checks || chosen || stage != 7) return 4;
  total = ~0U;
  if (enter(lo) || checks || chosen || stage != 7) return 5;
  total = 1024; badHeader = 1;
  if (enter(lo) || checks != 1 || chosen || stage != 7) return 6;
  badHeader = 0;
  if (enter(hi-total) || checks != 1 || chosen != 1 || probes != 1 ||
      published != first || stage) return 7;

  // A bogus mailbox goes to /chosen without probing its payload.
  box[0] = 0x314B44524E584E55ULL; box[1] = hi-24; box[2] = 24;
  if (enter(lo) || chosen || probes != 2 || published != box[1] || stage) return 8;
  box[2] = 25;
  if (enter(lo) || chosen != 1 || probes != 1 || published != first) return 9;
  box[1] = ~3ULL;
  if (enter(lo) || chosen != 1 || probes != 1 || published != first) return 10;
  box[1] = lo-1;
  if (enter(lo) || chosen != 1 || probes != 1 || published != first) return 11;
  box[1] = lo; box[2] = 23;
  if (enter(lo) || chosen != 1 || probes != 1 || published != first) return 12;
  box[2] = 0x10000001;
  if (enter(lo) || chosen != 1 || probes != 1 || published != first) return 13;
  box[2] = 24; badMagic = 1;
  if (enter(lo) || chosen != 1 || probes != 2 || published != first || stage != 8) return 14;

  // No source probes for invalid /chosen addresses. A raw source also needs
  // the rounded final sector, unlike a compressed source of the same size.
  box[0] = 0; first = lo-1;
  if (enter(lo) || probes || published || stage != 8) return 15;
  first = lo; last = hi+1;
  if (enter(lo) || probes || published || stage != 8) return 16;
  last = first;
  if (enter(lo) || probes || published || stage != 8) return 17;
  last = first-1;
  if (enter(lo) || probes || published || stage != 8) return 18;
  first = hi-511; last = hi;
  if (enter(lo) || probes != 1 || published || stage != 8) return 19;
  first = hi-512; last = hi-1;
  if (enter(lo) || probes != 1 || published != first || stage != 8) return 20;
  badMagic = 0; first = hi-511; last = hi;
  if (enter(lo) || published != first || stage) return 21;
  return 0;
}
'''


def synthetic(source):
    """Keep the actual branches leading up to packed decode or raw publication."""
    pub = source[source.index('STATIC\nVOID\nPublishInitrd ('):source.index('    UINT32 ChunkSize =')]
    pub = pub.replace('  EFI_STATUS  Status;', '  UINT8 *mRamBase;\n  UINT64 mSourceBytes, mLogicalBytes;')
    pub = pub.replace('  EFI_HANDLE  Handle;', '')
    pub = pub.replace('  CopyMem (Mailbox, (CONST VOID *)(UINTN)0xA70FF000ULL, sizeof (Mailbox));',
                      '  for (int i = 0; i < 3; ++i) Mailbox[i] = box[i];')
    pub += '    published = Start;\n    return;\n'
    pub += source[source.index('  } else {\n    DaguTraceStage (8U, 1U);'):
                  source.index('  mRamBase                = ')]
    pub += '  published = Start;\n}\n'
    entry = '''static int enter(UINT64 Dtb) {
  stage = sizes = checks = chosen = probes = 0;
  published = 0;
''' + source[source.index('  if (!DaguFdtRange (Dtb)'):]
    return MOCK + GUARDS + pub + entry + CASES


class TraceRangesTests(unittest.TestCase):
    def traced(self):
        if not RAM.is_file():
            self.skipTest('requires the adjacent pinned UniXNU source')
        return trace_ram(ram.fix_chunk_cache(RAM.read_bytes().replace(b'\r\n', b'\n')))

    def test_unknown_input(self):
        for bad in (b'', b'wrong\n', GUARDS.encode()):
            with self.assertRaises(ValueError):
                guard_ram(bad)

    def test_pinned_overlay_and_order(self):
        traced = self.traced()
        out = guard_ram(traced)
        self.assertEqual(sha256(out).hexdigest(), OUTPUT_SHA256)
        self.assertEqual(guard_ram(traced.replace(b'\n', b'\r\n')), out.replace(b'\n', b'\r\n'))
        for bad in (RAM.read_bytes(), ram.fix_chunk_cache(RAM.read_bytes()), out, traced + b' ',
                    traced.replace(b'\n', b'\r\n', 1)):
            with self.assertRaises(ValueError):
                guard_ram(bad)
        self.assertEqual(out.count(GUARDS.encode()), 1)
        self.assertEqual(out.count(b'DaguTraceStage ('), traced.count(b'DaguTraceStage ('))
        self.assertIn(b'CopyMem (Mailbox, (CONST VOID *)(UINTN)0xA70FF000ULL, sizeof (Mailbox));', out)
        self.assertIn(b'DaguRamRange (Mailbox[1], Mailbox[2]) &&\n      (CompareMem', out)
        self.assertLess(out.index(b'!DaguRamRange (Start, End - Start)'), out.index(b'mRamBase = (UINT8 *)'))
        self.assertIn(b'!DaguFdtRange (Dtb) || (FdtCheckHeader', out)

    def test_host_branches(self):
        code = synthetic(guard_ram(self.traced()).decode())
        for blocked in ('0xA70FF000', '0x9C000000', 'gBS->', '__asm__', 'CopyMem ('):
            self.assertNotIn(blocked, code)
        zig = shutil.which(os.environ.get('ZIG', 'zig'))
        cc = shutil.which(os.environ.get('CC', 'cc'))
        if not zig and (os.name == 'nt' or not cc):
            self.skipTest('set ZIG or use a native Unix C compiler')
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            env = dict(os.environ, TMP=tmp, TEMP=tmp, ZIG_GLOBAL_CACHE_DIR=str(work/'cache'),
                       ZIG_LOCAL_CACHE_DIR=str(work/'local'))

            def run(*args):
                subprocess.run(args, cwd=work, env=env, check=True, timeout=60)

            (work/'ranges.c').write_text(code, encoding='utf-8')
            flags = ['-std=c11', '-Wall', '-Wextra', '-Werror', '-O2']
            if zig:
                run(zig, 'clang', *flags, '-ffreestanding', '-target', 'aarch64-pc-windows-msvc',
                    '-c', 'ranges.c', '-o', 'arm.obj')
                self.assertEqual((work/'arm.obj').read_bytes()[:2], b'\x64\xaa')
            if os.name == 'nt':
                run(zig, 'clang', *flags, '-ffreestanding', '-target', 'x86_64-pc-windows-msvc',
                    '-c', 'ranges.c', '-o', 'ranges.obj')
                run(zig, 'lld-link', '/nologo', '/entry:main', '/nodefaultlib', '/subsystem:console',
                    '/out:ranges.exe', 'ranges.obj')
            else:
                run(*([cc] if cc else [zig, 'cc']), *flags, 'ranges.c', '-o', 'ranges.exe')
            run(work/'ranges.exe')


if __name__ == '__main__':
    unittest.main()
