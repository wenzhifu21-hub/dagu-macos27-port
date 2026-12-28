"""Host tests for third marker and immutable two-marker baseline."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import loader_handoff_trace as prior
import loader_ic_trace as new
import verify_loader_ic_trace as v
from test_verify_loader_handoff_trace import FUNC as PRIOR, sample_pe, sample_volume, sample_boot

FUNC=bytes.fromhex("df4f03d5e8031faa26003bd5c64c50d3870080d2e620c69ac70400d1040400b4091c40f9c90300b40a2040f90b2440f94ae101f1430300546bc100f1030300546b11099b6b090a8b5f9100f143000054684102d10ce09f520ce0bf720a0380d20d0c80d2ad1100f16c692db8c1ffff549f3f03d56e01278a6f8101912e7e0bd5ce01068bdf010feba3ffff546b01098b4a0500f161feff549f3f03d54500038b4400278a9f3f03d5247e0bd58400068b9f0005eba3ffff549f3f03d5880200b4eb0308aa0ca09452ecffbf720a0380d20d0c80d2ad1100f16c692db8c1ffff549f3f03d56e01278a6f8101912e7e0bd5ce01068bdf010feba3ffff546b01098b4a0500f161feff549f3f03d51f7508d59f3f03d5df3f03d5880200b40b810491ecff9f520ce0bf720a0380d20d0c80d2ad1100f16c692db8c1ffff549f3f03d56e01278a6f8101912e7e0bd5ce01068bdf010feba3ffff546b01098b4a0500f161feff549f3f03d5041038d584f87f9284f87d9284f87392041018d5df3f03d51f8708d59f3f03d5df3f03d520001fd6")

class Tests(unittest.TestCase):
    def test_source_exact(self):
        ref=os.getenv("DAGU_HANDOFF_REFERENCE")
        if not ref:self.skipTest("no reference Entry.S")
        source=Path(ref).read_bytes()
        old=prior.canonical(prior.overlay(source))
        candidate=prior.canonical(new.overlay(source))
        self.assertEqual(prior.sha(candidate),new.NEW_SHA)
        self.assertEqual(candidate.replace(new.REPLACEMENT,new.ANCHOR,1),old)
        self.assertEqual(new.overlay(prior.canonical(source).replace(b"\n",b"\r\n")),candidate.replace(b"\n",b"\r\n"))
        with self.assertRaises(ValueError):new.overlay(source+b"\n// drift")

    def test_stage_restore(self):
        ref=os.getenv("DAGU_HANDOFF_REFERENCE")
        if not ref:self.skipTest("no reference Entry.S")
        data=Path(ref).read_bytes()
        with TemporaryDirectory() as tmp:
            root=Path(tmp);entry=root/prior.REL
            entry.parent.mkdir(parents=True);entry.write_bytes(data)
            with patch.object(prior.subprocess,"check_output",side_effect=[prior.BASE_COMMIT+"\n",""]):
                with prior.staged(root,new.overlay):
                    self.assertEqual(entry.read_bytes(),new.overlay(data))
            self.assertEqual(entry.read_bytes(),data)
            with patch.object(prior.subprocess,"check_output",side_effect=[prior.BASE_COMMIT+"\n",""]):
                with self.assertRaises(RuntimeError):
                    with prior.staged(root,new.overlay):raise RuntimeError("simulated fault")
            self.assertEqual(entry.read_bytes(),data)
            self.assertFalse(entry.with_name("Entry.S.handoff-original").exists())

    def test_fingerprint_and_container(self):
        self.assertEqual(len(FUNC),400)
        self.assertEqual(FUNC[:280]+FUNC[360:],PRIOR)
        pe=sample_pe(FUNC)
        self.assertEqual(v.prove(pe)["function_sha256"],v.NEW_HASH)
        extracted=v.base.pe_from_volume(v.base.fv_from_fd(v.base.boot_fd(sample_boot(sample_volume(pe)))))
        self.assertEqual(extracted,pe)
        self.assertEqual(v.prove(extracted)["length"],400)
        bad=bytearray(FUNC);bad[300]^=1
        for candidate in (PRIOR,FUNC+FUNC,bytes(bad),FUNC+PRIOR):
            with self.assertRaises(ValueError):v.prove(sample_pe(candidate))

    def test_slots(self):
        for w,h,expected in [(155,48,False),(156,47,False),(156,48,True),(1600,2560,True)]:
            enabled=w>=156 and h>=48
            self.assertEqual(enabled,expected)
            if enabled:
                for pad in (0,64):
                    stride=4*w+pad;y=h-48
                    a,g,c=[y*stride+4*(w-x) for x in (156,120,84)]
                    self.assertEqual((g-a,c-g),(144,144))
                    for addr in (a,g,c):
                        self.assertGreaterEqual(addr,0)
                        self.assertLessEqual(addr+23*stride+96,h*stride)
                        self.assertLessEqual(addr%stride+96,stride)
                    self.assertLess(a+96,g);self.assertLess(g+96,c)

if __name__=="__main__":unittest.main()
