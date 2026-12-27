#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Assemble, but never execute, the two BootShim display checkpoints."""
from hashlib import sha256
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import ram_firmware as ram
from experiments.trace_shim import trace_shim

SOURCE = HERE.parents[3] / 'uefi-dagu/BootShim/BootShim.S'
ORIGINAL = 'fe358ad44c7b0d907cb15f7d9e51a98b9601607d5fca12c7f6c2780a9d43758e'
MARKED = 'a9ccc85a4d99794ac0c665621f2e1a162ed308b66520b34099a0dce64c173e21'
MACHINE = '340de4053687738ba4b99c0ee5cfd44d19738915cd88e5dea96de5df4bd3c830'


def assemble(work, source):
    """Read .text directly from Clang's relocatable ELF, without objcopy."""
    zig = shutil.which(os.environ.get('ZIG', 'zig'))
    clang = shutil.which('clang')
    if not zig and not clang:
        raise unittest.SkipTest('install clang or set ZIG to zig.exe')
    cc = [zig, 'clang'] if zig else [clang]
    env = dict(os.environ, TEMP=str(work), TMP=str(work), ZIG_GLOBAL_CACHE_DIR=str(work/'cache'),
               ZIG_LOCAL_CACHE_DIR=str(work/'local'))
    (work/'BootShim.S').write_bytes(source)
    subprocess.run([*cc, '--target=aarch64-linux-gnu', '-c', 'BootShim.S', '-o', 'BootShim.elf',
                    '-DREQUIRES_KERNEL_HEADER=1', '-DFD_BASE=0x9FC00000', '-DFD_SIZE=0x300000'],
                   check=True, cwd=work, env=env, timeout=60)
    elf = (work/'BootShim.elf').read_bytes()
    if elf[:6] != b'\x7fELF\x02\x01' or struct.unpack_from('<HH', elf, 16) != (1, 183):
        raise ValueError('expected AArch64 ELF64 object')
    start, = struct.unpack_from('<Q', elf, 40)
    stride, count, strings = struct.unpack_from('<HHH', elf, 58)
    sections = [struct.unpack_from('<IIQQQQIIQQ', elf, start + n*stride) for n in range(count)]

    def contents(section):
        return elf[section[4]:section[4]+section[5]]

    names = contents(sections[strings])
    idx, = [i for i, s in enumerate(sections) if names[s[0]:].startswith(b'.text\0')]
    if any(s[1] in (4, 9) and s[7] == idx and s[5] for s in sections):
        raise ValueError('BootShim .text has unresolved relocations')
    return contents(sections[idx])


class TraceShimTests(unittest.TestCase):
    def test_reject_unknown(self):
        for bad in (b'', b'_Start:\n_Entry:\n', b'_Entry:\n'*2):
            with self.assertRaisesRegex(ValueError, 'BootShim'):
                trace_shim(bad)

    def original(self):
        if not SOURCE.is_file():
            self.skipTest('requires adjacent uefi-dagu/BootShim/BootShim.S')
        source = SOURCE.read_bytes().replace(b'\r\n', b'\n')
        self.assertEqual(sha256(source).hexdigest(), ORIGINAL)
        return source

    def test_source_pin_and_newlines(self):
        original = self.original()
        marked = trace_shim(original)
        self.assertEqual(sha256(marked).hexdigest(), MARKED)
        self.assertEqual(trace_shim(original.replace(b'\n', b'\r\n')), marked)
        for bad in (marked, original + b' ', original.replace(b'br    x5', b'br    x0')):
            with self.assertRaises(ValueError):
                trace_shim(bad)

    def test_temporary_stage_restores_exact_bytes(self):
        original = self.original().replace(b'\n', b'\r\n')
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        path = root/'BootShim/BootShim.S'
        path.parent.mkdir()
        path.write_bytes(original)
        with ram.staged_shim(root):
            self.assertEqual(path.read_bytes(), trace_shim(original))
            with self.assertRaises(ValueError), ram.staged_shim(root):
                self.fail('nested staging must not overwrite the staged source')
        self.assertEqual(path.read_bytes(), original)
        with self.assertRaisesRegex(RuntimeError, 'assembly failed'), ram.staged_shim(root):
            self.assertEqual(sha256(path.read_bytes()).hexdigest(), MARKED)
            raise RuntimeError('assembly failed')
        self.assertEqual(path.read_bytes(), original)
        path.write_bytes(b'unexpected')
        with self.assertRaises(ValueError), ram.staged_shim(root):
            self.fail('unknown source staged')
        self.assertEqual(path.read_bytes(), b'unexpected')

    def test_arm64_encoding_and_copy_path(self):
        original = self.original()
        work = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        plain = assemble(work, original)
        marked = assemble(work, trace_shim(original))
        self.assertEqual((len(plain), len(marked)), (112, 224))
        self.assertEqual(sha256(marked).hexdigest(), MACHINE)
        self.assertEqual(ram.TRACE_SHIM_SHA256, MACHINE)
        self.assertEqual(marked[56:60], b'ARM\x64')
        # ADR x1, _Payload and B _Start must skip the ARM64 header.
        self.assertEqual(struct.unpack_from('<IIQQ', marked), (0x10000701, 0x1400000f,
                                                              0x9fc00000, ram.FD_SIZE + 224))
        self.assertEqual(marked[24:64], plain[24:64])
        self.assertEqual(marked[120:160], plain[64:104])  # FD copy, including skip branch
        self.assertEqual(marked[216:], plain[104:])      # BR x5 and original dead loop
        for index, offset in enumerate((64, 160)):
            # Exact register and branch encodings exclude changes to x0 (FDT),
            # x1, x5 or the stack. Each row advances 384 + 4096 + 1920 bytes.
            address = 0x9c000000 + 4 * (96*1600 + 64 + 128*index)
            expected = (0xd2800009 | ((address & 0xffff) << 5),
                        0xf2a00009 | ((address >> 16) << 5),
                        0x52800c0a, 0x12bfe00b, 0x52800c0c,  # 96 rows, white, 96 columns
                        0xb800452b, 0x7100058c, 0x54ffffc1,  # store w11, advance, loop
                        0x91400529, 0x911e0129, 0x7100054a, 0x54ffff21,
                        0xd5033f9f, 0xd5033fdf)               # DSB SY, ISB
            self.assertEqual(struct.unpack_from('<14I', marked, offset), expected)


if __name__ == '__main__':
    unittest.main()
