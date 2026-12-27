# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Dispatch map and numbered trace tests. The build checks the compiled table again."""
from pathlib import Path
import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import ram_firmware as ram
from experiments import trace_dispatch as trace

CORE = os.environ.get('DAGU_TEST_CORE')
ROOT = HERE.parents[3]
UEFI = ROOT / 'uefi-dagu'
PACKAGE = 'UniXNU/package/UniXNUPkg'


class DispatchTests(unittest.TestCase):
    def test_code_table_and_compiled_verifier(self):
        ids = [guid.bytes_le for guid in trace.drivers()]
        self.assertEqual(ids[35-10], UUID(ram.NEEDED['UniXNURamDiskDxe']).bytes_le)
        self.assertEqual(ids[84-10], UUID(ram.NEEDED['UniXNUDxe']).bytes_le)
        self.assertEqual(ids[85-10], UUID(ram.NEEDED['DarwinBoot']).bytes_le)
        self.assertEqual(trace.dispatch_helper().count('  { 0x'), 84)
        table = b''.join(ids)
        core = (bytes(16), 5, table)
        files = [(guid, 7, b'') for guid in ids]
        with patch.object(trace, '_files', return_value=files + [core]):
            trace.verify_panel(b'')
        cases = [files, files[:-1]+[core], files+[(bytes(16), 5, table[::-1])],
                 files+[(bytes(16), 5, table*2)]]
        cases += [files+[core, (UUID(guid).bytes_le, 7, b'')] for guid in trace.PARTITION_CLIENTS.values()]
        for invalid in cases:
            with patch.object(trace, '_files', return_value=invalid), self.assertRaises(ValueError):
                trace.verify_panel(b'')

    def test_filters_fail_closed(self):
        for path in trace.PINS:
            with self.assertRaisesRegex(ValueError, 'source'):
                trace.overlay(path, b'')
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            trace.substitute(b'xx', [('x', 'y')])
        if UEFI.exists():
            for name in ('DXE.inc', 'APRIORI.inc'):
                rel = ram.PKG + 'Include/' + name
                data = (UEFI / rel).read_bytes()
                orig = ram.update(rel, data)
                panel = ram.update(rel, data, panel=True)
                self.assertIn(b'PILProxyDxe.inf', panel)
                for driver in trace.PARTITION_CLIENTS:
                    inf = (driver + '.inf').encode()
                    self.assertIn(inf, orig)
                    self.assertNotIn(inf, panel)
                    with self.assertRaises(ValueError):
                        ram.update(rel, data.replace(inf, b'unknown.inf'), panel=True)

    def test_pinned_core(self):
        if not CORE:
            self.skipTest('set DAGU_TEST_CORE to a disposable Mu_Basecore tree')
        for rel in (trace.DISPATCH, trace.MAIN):
            before = (Path(CORE)/rel).read_bytes().replace(b'\r\n', b'\n')
            marked = trace.overlay(rel, before)
            crlf = before.replace(b'\n', b'\r\n')
            self.assertEqual(trace.overlay(rel, crlf), marked.replace(b'\n', b'\r\n'))
            with self.assertRaises(ValueError):
                trace.overlay(rel, marked)
            self.assertEqual(marked.count(trace.PANEL.encode()), 1)
            if rel == trace.DISPATCH:
                self.assertLess(marked.index(b'DaguTraceDispatch (&DriverEntry->FileName, 0U);'),
                                marked.index(b'Status = CoreLoadImage ('))
                self.assertEqual(marked.count(b'DaguTraceDispatch (&DriverEntry->FileName, 1U);'), 2)

    def test_stage_and_restore(self):
        if not CORE or not UEFI.is_dir():
            self.skipTest('requires pinned board and DAGU_TEST_CORE')
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        root = tmp / 'uefi-dagu'
        core = tmp / 'edk2'
        baseline = {}
        def copy(src, dest, rel):
            p = dest/rel
            p.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src/rel, p)
            baseline[p] = p.read_bytes()
        for rel in (*ram.FILTERS, ram.CONFIG, ram.PKG+'dagu.dsc', ram.SIL+'SiliciumPkg.dsc.inc',
                    ram.SIL+'Sec/Sec.c', trace.BDS):
            copy(UEFI, root, rel)
        for rel in (trace.DISPATCH, trace.MAIN):
            copy(Path(CORE), core, rel)
        for rel in (ram.RAM_INF, ram.RAM_C):
            copy(ROOT/PACKAGE, tmp/PACKAGE, rel)
        (root/ram.PKG/'Driver').mkdir(exist_ok=True)
        with self.assertRaisesRegex(RuntimeError, 'forced failure'), ram.staged(root, trace=True, panel_core=core):
            for p in [root/trace.BDS, root/ram.SIL/'Sec/Sec.c', root/ram.PKG/ram.RAM_C,
                      core/trace.MAIN, core/trace.DISPATCH]:
                self.assertIn(b'DaguTracePanel', p.read_bytes())
            self.assertIn(b'DaguFdtRange', (root/ram.PKG/ram.RAM_C).read_bytes())
            raise RuntimeError('forced failure')
        self.assertFalse((root/ram.PKG/ram.RAM_DRIVER).exists())
        for path, original in baseline.items():
            self.assertEqual(path.read_bytes(), original)


if __name__ == '__main__':
    unittest.main()
