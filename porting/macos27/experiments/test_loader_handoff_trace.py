"""Host-only regression tests for the pinned loader overlay. No device access."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import os
import sys
import hashlib
import loader_handoff_trace as t

# Reference original source is optionally supplied by local tests; CI reads
# the pinned checkout via --framework and validates without mutation.
REFERENCE = os.environ.get("DAGU_HANDOFF_REFERENCE")

class OverlayTests(unittest.TestCase):
    def source(self):
        if not REFERENCE:
            self.skipTest("no reference Entry.S supplied")
        return Path(REFERENCE).read_bytes()

    def test_exact_delta_and_endings(self):
        data = self.source()
        lf = t.canonical(data)
        self.assertEqual(t.sha(lf), t.BASE_LF_SHA256)
        out = t.overlay(lf)
        self.assertEqual(t.sha(out), "06cc9d5316e6a9e6bc630a0acb84766aabd2e28d24c5497d256b86359416e2f9")
        # Independently reverse only three exact, unique insertions.
        restored = out
        for old, new in reversed(t.ANCHORS):
            self.assertEqual(restored.count(new.encode()), 1)
            restored = restored.replace(new.encode(), old.encode(), 1)
        self.assertEqual(restored, lf)
        self.assertEqual(t.overlay(lf.replace(b"\n", b"\r\n")), out.replace(b"\n", b"\r\n"))
        self.assertEqual(out.split(b"10:\n",1)[1], b"  ic iallu\n"+lf.split(b"  ic iallu\n",1)[1])
        self.assertEqual(out.count(b"\n  br x1\n"), 1)

    def test_reject_different_source(self):
        data = self.source()
        for mutated in (data+b"\n// drift", data.replace(b"  ret",b"  nop",1), t.overlay(data)):
            with self.assertRaises(ValueError):
                t.overlay(mutated)

    def test_restore_success_and_failure(self):
        data = self.source()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            entry = root/t.REL
            entry.parent.mkdir(parents=True)
            entry.write_bytes(data)
            with patch.object(t.subprocess,"check_output",side_effect=[t.BASE_COMMIT+"\n",""]):
                with t.staged(root):
                    self.assertEqual(entry.read_bytes(),t.overlay(data))
            self.assertEqual(entry.read_bytes(),data)
            self.assertFalse(entry.with_name("Entry.S.handoff-original").exists())
            with patch.object(t.subprocess,"check_output",side_effect=[t.BASE_COMMIT+"\n",""]):
                with self.assertRaises(RuntimeError):
                    with t.staged(root):
                        raise RuntimeError("simulated build failure")
            self.assertEqual(entry.read_bytes(),data)
            self.assertFalse(entry.with_name("Entry.S.handoff-original").exists())

    def test_order_and_bounds(self):
        # Independent address arithmetic for the extra 24x24 marker.
        def marker(width,height,stride,base):
            if not base or width<120 or height<48:
                return None,None
            green=base+(height-48)*stride+(width-120)*4
            amber=green-144 if width>=156 else None
            return green,amber
        for w,h,expected in [(119,48,False),(120,48,False),(155,48,False),(156,47,False),(156,48,True),(1600,2560,True)]:
            for padding in (0,64):
                stride=4*w+padding; base=0x9c000000
                green,amber=marker(w,h,stride,base)
                self.assertEqual(amber is not None,expected)
                if amber is not None:
                    self.assertGreaterEqual(amber,base)
                    self.assertLessEqual(amber+23*stride+96,base+h*stride)
                    self.assertEqual(green-amber,144)
                    self.assertLess(amber+96,green)
        self.assertEqual(marker(1600,2560,6400,0),(None,None))

if __name__ == "__main__":
    unittest.main()
