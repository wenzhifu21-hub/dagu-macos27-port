#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Synthetic checks for the QEMU harness. No proprietary files required."""
import hashlib
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import Mock

import diagnose as d
import qemu_trace as q


class LayoutTests(unittest.TestCase):
    @staticmethod
    def synthetic_kernel():
        kernel = Mock()
        kernel.base = 0xfffffff007004000
        kernel.blob = bytearray(1024)
        kernel.entries = {d.KERNEL: (kernel.base+512, 512)}
        kernel._commands = lambda off, kinds: ([(0x19,0,72),(0x19,72,72),(5,144,288)] if off == 0
                                                else [(5,512,288)])
        for off in (144,512):
            struct.pack_into('<II',kernel.blob,off+8,6,68)
            struct.pack_into('<Q',kernel.blob,off+272,kernel.base+0x100)
        for off,base in ((0,kernel.base),(72,kernel.base+0x8000)):
            struct.pack_into('<4Q',kernel.blob,off+24,base,0x8000,0,1024)
        kernel.executable = lambda addr: addr in (kernel.base+0x100,kernel.base+0x104)
        return kernel

    def test_inner_and_outer_thread(self):
        kernel = self.synthetic_kernel()
        _,pc,args = d.layout(kernel)
        self.assertEqual(pc,d.PHYS + 0x100)
        self.assertEqual(args,d.PHYS + 0x10000)
        struct.pack_into('<Q',kernel.blob,512+272,kernel.base+0x104)
        with self.assertRaisesRegex(ValueError,'entry mismatch'):
            d.layout(kernel)

    def test_thread_state_count(self):
        kernel = self.synthetic_kernel()
        struct.pack_into('<I',kernel.blob,144+12,69)
        with self.assertRaisesRegex(ValueError,'ARM_THREAD_STATE64'):
            d.layout(kernel)

    def test_reject_wrong_aligned_offset(self):
        kernel = self.synthetic_kernel()
        kernel.base += 0x200000
        for off in (144,512):
            struct.pack_into('<Q',kernel.blob,off+272,kernel.base+0x100)
        with self.assertRaisesRegex(ValueError,'alignment'):
            d.layout(kernel)

    def test_reject_segment_overlap_or_truncation(self):
        for field, value in ((24,0xfffffff007004008),(48,1025),(32,256<<20)):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError,'segment'):
                kernel = self.synthetic_kernel()
                struct.pack_into('<Q',kernel.blob,72+field,value)
                d.layout(kernel)

    def test_ranges(self):
        old, full = d.memory(8320), d.memory(9216)
        self.assertEqual(old['adt_tail_outside_qemu'], 896 << 20)
        self.assertEqual(full['adt_tail_outside_qemu'], 0)
        self.assertEqual(old['xnu_range'], ['0xc1004000','0x241004000'])
        self.assertEqual(old['xnu_range'], full['xnu_range'])
        self.assertEqual(full['offset_in_32_mib'], '0x1004000')
        self.assertEqual(d.RESERVE, 96 << 20)
        with self.assertRaises(ValueError):
            d.memory(1024)

    def test_header_and_alignment(self):
        top, tree, va = 0xcc2c8000, 0xca4f0000, 0xfffffff007004000
        data = d.boot_args(va, top, tree, 17680, '-v')
        self.assertEqual(len(data), 0x480)
        self.assertEqual(struct.unpack_from('<HHI4Q',data), (2,2,0,va,d.PHYS,d.WINDOW,top))
        self.assertEqual(struct.unpack_from('<6Q',data,0x28), (0x9c000000,1,6400,1600,2560,32))
        self.assertEqual(struct.unpack_from('<QI',data,0x60), (tree-d.PHYS+va,17680))
        self.assertEqual(data[0x6c:0x6f], b'-v\0')
        self.assertEqual(struct.unpack_from('<QQ',data,0x470), (0,d.WINDOW))
        self.assertEqual(d.align(tree+17680), 0xca4f8000)
        self.assertEqual(d.align(top), top)

    def test_bad_head_or_command_line(self):
        for line in ('', 'a'*1001, '-v\0arg', 'a  b', 'a\nb', '\u00e0'):
            with self.subTest(line=line), self.assertRaises(ValueError):
                d.boot_args(1, 0xcc2c8000, 0xca4f0000, 17680, line)
        for end in (0xca4f0001, d.PHYS+d.WINDOW-d.RESERVE+1):
            with self.assertRaises(ValueError):
                d.boot_args(1, end, 0xca4f0000, 17680, '-v')

    def test_only_zeroed_unique_loader_slot(self):
        prefix = struct.pack('<32sI', b'GpuAddon',16)
        raw = b'other' + prefix + bytes(16) + b'end'
        tree = bytearray(raw)
        d.place(tree,'GpuAddon',0xcba30000,123)
        self.assertEqual(tree, b'other'+prefix+struct.pack('<QQ',0xcba30000,123)+b'end')
        for bad in (raw+raw, raw[:-5], b'', tree, raw+prefix):
            with self.assertRaises(ValueError):
                d.place(bytearray(bad),'GpuAddon',123,567)

    def test_reject_modified_receipt_and_member(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Only canonicalize the freshly created test directory. Real
            # caller-supplied inputs must still reject symlink components.
            root = Path(tmp).resolve(strict=True)
            report = {key+'_sha256': '0'*64 for key in d.wb.PAYLOADS.values()}
            report.update(kernel_args='-v', payload_bytes=224<<20, payload_sha256='0'*64)
            content = json.dumps(report).encode('ascii')
            (root/'receipt.json').write_bytes(content)
            (root/'kernel.macho').write_bytes(b'fixture')
            with self.assertRaisesRegex(ValueError, 'receipt.json SHA-256'):
                d.verified_files(None, root, '0'*64, root/'output')
            with self.assertRaisesRegex(ValueError, 'kernel.macho SHA-256'):
                d.verified_files(None, root, hashlib.sha256(content).hexdigest(), root/'output')
            with self.assertRaisesRegex(ValueError, 'independently verified'):
                d.verified_files(None, root, 'invalid', root/'output')

    def test_boot_pin_before_decoding(self):
        with tempfile.TemporaryDirectory() as tmp:
            boot = Path(tmp).resolve(strict=True)/'fixture.img'
            boot.write_bytes(b'not an image')
            with self.assertRaisesRegex(ValueError, 'SHA-256 mismatch'):
                d.verified_files(boot,None,'1'*64,boot.parent)

    def test_no_device_or_remote_paths(self):
        for name in (r'\\host\share\image', r'\\.\PhysicalDrive0', r'C:\work\image:ads'):
            with self.assertRaises(ValueError):
                d.wb.file_info(Path(name), 1024)

    def test_private_destination(self):
        for path in (d.DEVICE, d.HERE):
            with self.assertRaisesRegex(ValueError,'outside'):
                d.run(Mock(scratch=path))


class TraceTests(unittest.TestCase):
    vector = 0xfffffff00bcb8000
    pcs = {i:name for i,name in enumerate(('__start','_start_first_cpu',*q.MILESTONES), 1)}

    def setUp(self):
        self.trace = q.Trace(self.pcs, 0xaa, 0xbb)

    @staticmethod
    def explain(event):
        site, insn = {1: ('_arm_init+0x5d4','pacda'), 2: ('fleh_dispatch64+0x0','pacia'),
                      3: ('_vm_sanitize_addr_size+0x1e4','brk')}[event['elr']]
        return dict(number=event['number'], esr=hex(event['esr']), site=site, instruction=insn)

    def banner(self, freq=q.FREQUENCY):
        for line in ('CurrentEL=0x4', 'MMFR0=0x101122', f'CNTFRQ={freq:#x}', 'entering unchanged kernel'):
            self.trace.line(('ENTRY-PROBE: '+line+'\r\n').encode())

    def stage(self, index, arg=None):
        if arg is None:
            arg = 0xaa if index < 3 else 0xbb
        return self.trace.line(f' PC={index:016x} X00={arg:016x} X01=0\n'.encode())

    def start(self):
        self.banner()
        for i in (1,2,3):
            self.stage(i)

    def exception(self, no, pc, esr=0x2000000):
        result = None
        for line in (f'Taking exception {no} [fixture] on CPU 0', '...from EL1 to EL1',
                     f'...with ESR 0x0/{esr:#x}', f'...with ELR {pc:#x}',
                     f'...to EL1 PC {self.vector:#x} PSTATE 0x3c5'):
            result = self.trace.line((line+'\n').encode())
        return result

    def test_banner_and_first_argument(self):
        with self.assertRaisesRegex(ValueError, 'counter'):
            self.banner(24_000_000)

    def test_requires_actual_pc(self):
        self.trace.line(b'0x00000001: 14000000 b .\n')
        self.assertFalse(self.trace.stages)
        with self.assertRaisesRegex(ValueError, 'handoff'):
            self.stage(1)

    def test_bad_args(self):
        self.banner()
        with self.assertRaisesRegex(ValueError, 'handoff'):
            self.stage(1,0)

    def test_undefined_budget(self):
        self.start()
        self.exception(1,1)
        for _ in range(6):
            self.assertIsNone(self.exception(1,2))
        self.assertEqual(self.exception(1,2), 'fault-limit')
        self.assertTrue(self.trace.result('cortex-a55','fault-limit',self,1200)['matched_sixth_trace'])
        self.assertFalse(self.trace.result('max','fault-limit',self,1200)['matched_sixth_trace'])

    def test_wrong_exception_site_or_syndrome(self):
        self.start()
        for _ in range(8):
            self.exception(1,2,esr=0x3000000)
        self.assertFalse(self.trace.result('cortex-a76','fault-limit',self,123)['matched_sixth_trace'])

    def test_mismatched_el1_vector(self):
        self.start()
        for i in range(8):
            self.exception(1, 1 if i == 0 else 2)
        self.vector += 0x200
        self.assertFalse(self.trace.result('cortex-a55','fault-limit',self,123)['matched_sixth_trace'])

    def test_incomplete_exception_rejected(self):
        self.trace.line(b'Taking exception 1 [fixture] on CPU 0')
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            self.trace.line(b'...to EL1 PC 0x1234 PSTATE 0x3c5')

    def max_trace(self, count, early=False):
        self.start()
        for index in range(4,len(self.pcs)):
            if early and index == len(self.pcs)-1:
                self.exception(7,3,0xf200bffc)
            self.stage(index)
        for _ in range(count):
            self.exception(4,0x1240,0x96000047)
            self.trace.line(b'Exception return from AArch64 EL1 to AArch64 EL1 PC 0x1240')
        if not early:
            self.exception(7,3,0xf200bffc)
        self.assertEqual(self.stage(len(self.pcs)), 'panic')
        return self.trace.result('max','panic',self,70)

    def test_max_reaches_panic_after_breakpoint(self):
        result = self.max_trace(84)
        self.assertTrue(result['matched_sixth_trace'])
        self.assertEqual(result['el1_returns'], 84)
        self.assertFalse(self.trace.result('max','time-limit',self,70)['matched_sixth_trace'])

    def test_max_fewer_returns_do_not_match(self):
        self.assertFalse(self.max_trace(83)['matched_sixth_trace'])

    def test_max_premature_breakpoint_does_not_match(self):
        self.assertFalse(self.max_trace(84,early=True)['matched_sixth_trace'])

    def test_premature_undefined_does_not_match(self):
        self.banner()
        self.stage(1)
        self.stage(2)
        self.exception(1,1)
        self.stage(3)
        for _ in range(7):
            self.exception(1,2)
        self.assertFalse(self.trace.result('cortex-a55','fault-limit',self,1200)['matched_sixth_trace'])

    def test_unmatched_abort_return_rejected(self):
        self.start()
        self.exception(4,0x1240,0x96000047)
        self.trace.line(b'Exception return from AArch64 EL1 to AArch64 EL1 PC 0x1244')
        result = self.trace.result('max','time-limit',self,70)
        self.assertTrue(result['unpaired_return'])
        self.assertFalse(result['matched_sixth_trace'])


class ProcessTests(unittest.TestCase):
    def test_fixed_guest_interfaces(self):
        for cpu in q.CPUS:
            cmd = q.command('qemu',cpu,9216,[0x1000])
            self.assertEqual(cmd[cmd.index('-cpu')+1], f'{cpu},cntfrq=19200000')
            self.assertEqual(cmd[cmd.index('-nic')+1],'none')
            self.assertEqual(cmd[cmd.index('-monitor')+1],'none')
            self.assertEqual(cmd[cmd.index('-serial')+1],'stdio')
            self.assertIn('-nodefaults', cmd)
            self.assertIn('-no-user-config', cmd)
            self.assertNotIn('-drive',cmd)
            self.assertNotIn('-netdev',cmd)
            self.assertEqual([s for s in cmd if 'file=' in s], [
                'loader,file=guest.bin,addr=0xc1004000,force-raw=on',
                'loader,file=entry.bin,addr=0x40200000,force-raw=on,cpu-num=0'])

    def test_no_extra_options(self):
        for cpu,ram in [('max,flag=off',8320),('max','8192M'),('other',9216)]:
            with self.assertRaises(ValueError):
                q.command('qemu',cpu,ram,[0x1000])

    def child(self, code, seconds=5):
        return q.capture([sys.executable,'-B','-c',code],Path.cwd(),os.environ.copy(),
                         q.Trace({},0,0),seconds)

    def test_timeout(self):
        self.assertEqual(self.child('import time; time.sleep(15)',1),('time-limit',0))

    def test_byte_budget(self):
        stop,size = self.child("import sys; sys.stdout.buffer.write((b'x'*1023+b'\\n')*520)")
        self.assertEqual((stop,size),('byte-limit',q.MAX_BYTES))

    def test_reject_oversized_line(self):
        with self.assertRaisesRegex(ValueError, 'oversize'):
            self.child("print('x'*5000)")

    def test_early_exit_is_failure(self):
        with self.assertRaisesRegex(ValueError, 'code 5'):
            self.child('raise SystemExit(5)')

    def test_invalid_time_never_runs(self):
        with self.assertRaisesRegex(ValueError, 'timeout'):
            q.capture([],None,None,Mock(),0)


if __name__ == '__main__':
    unittest.main()
