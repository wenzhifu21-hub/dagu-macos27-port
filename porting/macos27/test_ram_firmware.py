"""Exercise the UEFI source selection and the compressed FD verifier offline."""
import gzip
import hashlib
from unittest.mock import patch
import lzma
import os
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import uuid

import ram_firmware as ram

WORK = Path(__file__).resolve().parents[3]
PACKAGE = 'UniXNU/package/UniXNUPkg'


def run_cache_probe(tmp, driver):
    """Compile the actual DXE reader with an EFI decoder that fails after writing."""
    body = driver[driver.index('STATIC UINT8                    *mRamBase;'):
                  driver.index('STATIC\nEFI_STATUS\nEFIAPI\nRamBlockReset')]
    source = r'''
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
typedef uint8_t UINT8;
typedef uint32_t UINT32;
typedef uint64_t UINT64;
typedef size_t UINTN;
typedef int EFI_STATUS;
typedef int EFI_BLOCK_IO_MEDIA;
#define STATIC static
#define CONST const
#define VOID void
#define IN
#define MAX_UINT32 UINT32_MAX
#define MIN(a,b) ((a) < (b) ? (a) : (b))
#define EFI_ERROR(s) ((s) != 0)
#define EFI_SUCCESS 0
#define EFI_INVALID_PARAMETER 1
#define EFI_COMPROMISED_DATA 2
#define EFI_OUT_OF_RESOURCES 3
#define AllocatePool malloc
#define FreePool free
static UINT32 ReadUnaligned32(const UINT32 *p) { UINT32 n; memcpy(&n, p, 4); return n; }
typedef struct {
    int (*GetInfo)(void *, UINT8 *, UINT32, UINT32 *, UINT32 *);
    int (*Decompress)(void *, UINT8 *, UINT32, UINT8 *, UINT32, void *, UINT32);
} EFI_DECOMPRESS_PROTOCOL;
''' + body + r'''
static int calls;
static int info(void *d, UINT8 *p, UINT32 n, UINT32 *size, UINT32 *scratch) {
    *size = PACKED_CHUNK_SIZE;
    *scratch = 0;
    return 0;
}
static int decode(void *d, UINT8 *p, UINT32 n, UINT8 *dst, UINT32 size, void *s, UINT32 sn) {
    ++calls;
    dst[0] = *p;
    if (*p == 2 && calls == 2) return EFI_COMPROMISED_DATA;
    memset(dst, *p, size);
    return 0;
}
int main(void) {
    static UINT8 packed[56], cache[PACKED_CHUNK_SIZE];
    const UINT32 table[] = {40, 8, 48, 8};
    EFI_DECOMPRESS_PROTOCOL decoder = {info, decode};
    (void)mMedia;
    memcpy(packed + PACKED_HEADER_SIZE, table, sizeof(table));
    packed[40] = 1; packed[48] = 2;
    mRamBase = packed; mSourceBytes = sizeof(packed);
    mChunkCount = 2; mLogicalBytes = 2 * PACKED_CHUNK_SIZE;
    mChunkCache = cache; mDecompress = &decoder;
    if (ReadPackedChunk(0) || ReadPackedChunk(0) || calls != 1) return 1;
    if (ReadPackedChunk(1) != EFI_COMPROMISED_DATA || cache[0] != 2) return 2;
    if (ReadPackedChunk(0) || cache[0] != 1 || calls != 3) return 3;
    if (ReadPackedChunk(1) || ReadPackedChunk(1) || cache[0] != 2 || calls != 4) return 4;
    return 0;
}
'''
    (tmp / 'cache.c').write_text(source, encoding='utf-8')
    env = os.environ.copy()
    if os.name == 'nt':
        from run_windows_drivers import windows_sdk
        zig = shutil.which(os.environ.get('ZIG', 'zig'))
        if not zig:
            raise unittest.SkipTest('set ZIG to compile the DXE cache regression')
        headers, libs = windows_sdk()
        env.update(TEMP=str(tmp), TMP=str(tmp), LIB=os.pathsep.join(map(str, libs)))
        args = [zig, 'clang', '-target', 'x86_64-pc-windows-msvc', '-nostdinc']
        for path in (Path(zig).resolve().parent / 'lib/include', *headers):
            args += ['-isystem', path]
        subprocess.run([*args, '-c', 'cache.c', '-o', 'cache.obj'], check=True, cwd=tmp, env=env)
        subprocess.run([zig, 'lld-link', '/NOLOGO', '/SUBSYSTEM:CONSOLE', 'cache.obj', '/OUT:cache.exe',
                        'libcmt.lib', 'libvcruntime.lib', 'libucrt.lib', 'kernel32.lib'],
                       check=True, cwd=tmp, env=env)
    else:
        subprocess.run([os.environ.get('CC', 'cc'), '-std=c11', 'cache.c', '-o', 'cache.exe'],
                       check=True, cwd=tmp)
    return subprocess.run([tmp / 'cache.exe'], cwd=tmp, env=env).returncode


def fixture(files):
    vol = bytearray(b'\xff' * 4096)
    struct.pack_into('<Q4s', vol, 32, len(vol), b'_FVH')
    struct.pack_into('<HHH', vol, 48, 72, 0, 0)
    at = 72
    for value in files:
        struct.pack_into('<16sHBBI', vol, at, uuid.UUID(value).bytes_le, 0, 7, 0, 24)
        at += 24
    body = lzma.compress(b'\x04\0\0\x17' + vol, format=lzma.FORMAT_ALONE)
    section = struct.pack('<I16sHH', (2 << 24) + 24 + len(body), ram.GUID, 24, 1) + body
    return section.ljust(ram.FD_SIZE, b'\xff')


class FirmwareTests(unittest.TestCase):
    def test_decoder_overwrites_old_chunk_on_failure(self):
        src = WORK / PACKAGE / ram.RAM_C
        if not src.is_file():
            self.skipTest('UniXNU needed for decoder checks')
        original = src.read_text(encoding='utf-8')
        fixed = ram.fix_chunk_cache(original.encode()).decode()
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(run_cache_probe(Path(folder), original), 3)
            self.assertEqual(run_cache_probe(Path(folder), fixed), 0)
        with self.assertRaisesRegex(ValueError, 'decoder'):
            ram.fix_chunk_cache(b'unexpected driver')
        with self.assertRaisesRegex(ValueError, 'decoder'):
            ram.fix_chunk_cache(fixed.encode())

    def test_restore_staging(self):
        from experiments import ram_manager
        source = WORK / 'uefi-dagu'
        if not source.is_dir() or not (WORK / PACKAGE).is_dir():
            self.skipTest('uefi-dagu and UniXNU needed for source checks')
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / 'uefi-dagu'
        (tmp / ram.PKG / 'Driver').mkdir(parents=True)
        package = tmp.parent / PACKAGE
        original = {}
        for rel in (*ram.FILTERS, ram.CONFIG, ram.PKG+'dagu.dsc', ram.SIL+'SiliciumPkg.dsc.inc',
                    ram.SIL+'Sec/Sec.c', *ram_manager.PINS):
            target = tmp / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / rel, target)
            original[target] = target.read_bytes()
        for rel in (ram.RAM_INF, ram.RAM_C):
            target = package / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(WORK / PACKAGE / rel, target)
            original[target] = target.read_bytes()
        staged_dir = tmp / ram.PKG / ram.RAM_DRIVER

        def check_driver():
            for rel in ('dagu.dsc', 'Include/DXE.inc'):
                text = (tmp / ram.PKG / rel).read_text(encoding='utf-8')
                self.assertEqual(text.count('daguPkg/' + ram.RAM_INF), 1)
                self.assertNotIn('UniXNUPkg/' + ram.RAM_INF, text)
            self.assertEqual((tmp / ram.PKG / ram.RAM_INF).read_bytes(), original[package / ram.RAM_INF])
            self.assertEqual((tmp / ram.PKG / ram.RAM_C).read_bytes(),
                             ram.fix_chunk_cache(original[package / ram.RAM_C]))

        with self.assertRaisesRegex(RuntimeError, 'compiler'):
            with ram.staged(tmp):
                for rel in ram_manager.PINS:
                    self.assertEqual((tmp / rel).read_bytes(), original[tmp / rel])
                for rel, names in ram.FILTERS.items():
                    data = (tmp / rel).read_bytes()
                    for name in names:
                        self.assertNotIn(('/' + name + '.inf').encode(), data)
                self.assertIn(b'"EnableLogFsSyncInRetail", 0x0', (tmp / ram.CONFIG).read_bytes())
                check_driver()
                raise RuntimeError('compiler')
        self.assertFalse(staged_dir.exists())
        expected = ram_manager.stage_plan(tmp)
        with self.assertRaisesRegex(RuntimeError, 'RAM compiler'):
            with ram.staged(tmp, trace=True, strict_ram=True):
                for file, (before, after) in expected.items():
                    self.assertNotEqual(before, after)
                    self.assertEqual(file.read_bytes(), after)
                self.assertIn(b'DaguTraceStage (10U', (tmp / ram.PKG / ram.RAM_C).read_bytes())
                raise RuntimeError('RAM compiler')
        self.assertFalse(staged_dir.exists())
        for file, old in original.items():
            self.assertEqual(old, file.read_bytes())
        library = tmp / ram_manager.LIBRARY
        library.write_bytes(original[library] + b'\n')
        with self.assertRaisesRegex(ValueError, 'unexpected RAM discovery source'), ram.staged(tmp, strict_ram=True):
            self.fail('accepted changed RAM library')
        self.assertFalse(staged_dir.exists())
        library.write_bytes(original[library])
        with ram.staged(tmp):
            # The real preflight runs *after* staging. Supply stand-ins for
            # its pipa blobs and verify both firmware references still resolve.
            prepare = Path(__file__).resolve().parents[2] / 'scripts/dagu/prepare-dagu-firmware.py'
            for rel in runpy.run_path(str(prepare))['REQUIRED']:
                placeholder = tmp / 'Binaries/pipa' / rel
                placeholder.parent.mkdir(parents=True, exist_ok=True)
                placeholder.touch()
            acpi = tmp / 'Silicium-ACPI/Platforms/Xiaomi/pipa'
            acpi.mkdir(parents=True)
            (acpi / 'AcpiTables.inf').touch()
            (tmp / 'Resources/DTBs').mkdir(parents=True)
            (tmp / 'Resources/DTBs/dagu.dtb').write_bytes(b'\xd0\x0d\xfe\xed')
            subprocess.run([sys.executable, prepare], cwd=tmp, check=True,
                           env=dict(os.environ, UNIXNU_UEFI=str(tmp)), stdout=subprocess.PIPE)
            check_driver()
        self.assertFalse(staged_dir.exists())
        with self.assertRaisesRegex(RuntimeError, 'trace compiler'):
            with ram.staged(tmp, trace=True):
                self.assertIn(b'DaguTraceStage (10U', (tmp / ram.PKG / ram.RAM_C).read_bytes())
                self.assertIn(b'DaguTraceStage (2U', (tmp / ram.SIL / 'Sec/Sec.c').read_bytes())
                order = (tmp / ram.PKG / 'Include/APRIORI.inc').read_bytes()
                self.assertLess(order.index(b'UniXNURamDiskDxe.inf'), order.index(b'ScmDxeLA.inf'))
                raise RuntimeError('trace compiler')
        self.assertFalse(staged_dir.exists())
        for file, old in original.items():
            self.assertEqual(old, file.read_bytes())
        staged_dir.mkdir()
        with self.assertRaisesRegex(ValueError, 'new RAM driver'), ram.staged(tmp):
            self.fail('overwrote an existing driver')
        staged_dir.rmdir()
        bad = tmp / (ram.PKG+'Include/DXE.inc')
        bad.write_bytes(bad.read_bytes().replace(b'DiskIoDxe.inf', b'Gone.inf'))
        with self.assertRaisesRegex(ValueError, 'DiskIoDxe'), ram.staged(tmp):
            self.fail('accepted an incomplete tree')

    def test_boot_round_trip(self):
        fd = fixture(ram.NEEDED.values())
        head = bytearray(4096)
        head[:8] = b'ANDROID!'
        shim = bytearray(112)
        shim[56:60] = b'ARM\x64'
        struct.pack_into('<QQ', shim, 8, 0x9fc00000, len(shim)+len(fd))
        dtb = struct.pack('>II32x', 0xd00dfeed, 40)
        self.enterContext(patch.object(ram, 'DTB_SHA256', hashlib.sha256(dtb).hexdigest()))
        data = gzip.compress(shim + fd) + dtb
        struct.pack_into('<I', head, 8, len(data))
        struct.pack_into('<II', head, 36, 4096, 1)
        self.assertEqual(ram.check_boot(head+data), ram.check_fd(fd))
        with self.assertRaisesRegex(ValueError, 'diagnostic shim'):
            ram.check_boot(head+data, require_trace=True)
        with self.assertRaisesRegex(ValueError, 'DTB'):
            ram.check_boot(head + data[:-4] + b'xxxx')
        with self.assertRaisesRegex(ValueError, 'transport'):
            ram.check_boot(head + data[:-40] + bytes(40))
        shim[56] ^= 1
        data = gzip.compress(shim + fd) + dtb
        struct.pack_into('<I', head, 8, len(data))
        with self.assertRaisesRegex(ValueError, 'ARM64'):
            ram.check_boot(head + data)

    def test_reject_unsafe_drivers(self):
        for name, value in ram.BLOCKED.items():
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                ram.check_fd(fixture([*ram.NEEDED.values(), value]))

    def test_required_drivers(self):
        for name in ram.NEEDED:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                ram.check_fd(fixture(v for k, v in ram.NEEDED.items() if k != name))

    def test_bad_volume(self):
        for fd in (bytes(8), bytes(ram.FD_SIZE)):
            with self.assertRaises(ValueError):
                ram.check_fd(fd)
        with self.assertRaisesRegex(ValueError, 'length'):
            v = bytearray(b'\xff'*512)
            struct.pack_into('<Q4s', v, 32, len(v), b'_FVH')
            struct.pack_into('<HHH', v, 48, 72, 0, 0)
            v[72:96] = bytes(24)
            ram.check_volume(v)


if __name__ == '__main__':
    unittest.main()
