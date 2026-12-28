"""Pinned source restoration, standalone C boundaries, and firmware parser tests."""
import os,shutil,subprocess,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import loader_handoff_trace as base
import loader_poc_fix_trace as new
import verify_loader_poc_fix_trace as v
from test_loader_ic_trace import FUNC as PRIOR
from test_verify_loader_handoff_trace import sample_pe,sample_volume,sample_boot
FUNC=bytes.fromhex("df4f03d5e8031faa26003bd5c64c50d3870080d2e620c69ac70400d1040400b4091c40f9c90300b40a2040f90b2440f94ae101f1430300546bc100f1030300546b11099b6b090a8b5f9100f143000054684102d10ce09f520ce0bf720a0380d20d0c80d2ad1100f16c692db8c1ffff549f3f03d56e01278a6f8101912e7e0bd5ce01068bdf010feba3ffff546b01098b4a0500f161feff549f3f03d54500038b4400278a9f3f03d5247e0bd58400068b9f0005eba3ffff549f3f03d5880200b4eb0308aa0ca09452ecffbf720a0380d20d0c80d2ad1100f16c692db8c1ffff549f3f03d56e01278a6f8101912e7e0bd5ce01068bdf010feba3ffff546b01098b4a0500f161feff549f3f03d5a4f7ff1065050010a50400d18400278aa500278a247a0bd59f0005eb600000548400068bfcffff179f3f03d51f7508d59f3f03d5df3f03d5880200b40b810491ecff9f520ce0bf720a0380d20d0c80d2ad1100f16c692db8c1ffff549f3f03d56e01278a6f8101912e7e0bd5ce01068bdf010feba3ffff546b01098b4a0500f161feff549f3f03d5041038d584f87f9284f87d9284f87392041018d5df3f03d51f8708d59f3f03d5df3f03d520001fd6")
PRE=b'typedef unsigned long long UINT64;\ntypedef unsigned long long UINTN;\ntypedef unsigned int UINT32;\ntypedef unsigned char UINT8;\ntypedef unsigned char BOOLEAN;\ntypedef unsigned int EFI_MEMORY_TYPE;\ntypedef struct {UINT32 Type;UINT32 Pad;UINT64 PhysicalStart;UINT64 VirtualStart;UINT64 NumberOfPages;UINT64 Attribute;} EFI_MEMORY_DESCRIPTOR;\n#define CONST const\n#define STATIC static\n#define TRUE 1\n#define FALSE 0\n#define NULL ((void*)0)\n#define MAX_UINT64 0xffffffffffffffffULL\n#define EFI_PAGE_SIZE 4096ULL\n'
CASES=b'\nint main(void) {\n UINT64 start=0,end=0;\n EFI_MEMORY_DESCRIPTOR valid[]={{3,0,0x1000,0,1,0},{3,0,0x2000,0,1,0}};\n EFI_MEMORY_DESCRIPTOR gap[]={{3,0,0x1000,0,1,0},{3,0,0x3000,0,1,0}};\n EFI_MEMORY_DESCRIPTOR wrong[]={{3,0,0x1000,0,1,0},{7,0,0x2000,0,1,0}};\n EFI_MEMORY_DESCRIPTOR overlap[]={{3,0,0x1000,0,2,0},{3,0,0x1000,0,1,0}};\n EFI_MEMORY_DESCRIPTOR late_overlap[]={{3,0,0x1000,0,3,0},{7,0,0x2000,0,1,0}};\n EFI_MEMORY_DESCRIPTOR late_same[]={{3,0,0x1000,0,3,0},{3,0,0x2000,0,1,0}};\n EFI_MEMORY_DESCRIPTOR misaligned[]={{3,0,0x1001,0,2,0}};\n EFI_MEMORY_DESCRIPTOR overflow[]={{3,0,0xfffffffffffff000ULL,0,2,0}};\n if(!HandoffCodeBounds(0x1000,0x2000,0x1fe0,0x2010,64,&start,&end)||start!=0x1fc0||end!=0x2040)return 1;\n if(!HandoffCodeCovered(valid,sizeof(valid),sizeof(valid[0]),start,end,3))return 2;\n if(HandoffCodeCovered(gap,sizeof(gap),sizeof(gap[0]),start,end,3))return 3;\n if(HandoffCodeCovered(wrong,sizeof(wrong),sizeof(wrong[0]),start,end,3))return 4;\n if(HandoffCodeCovered(overlap,sizeof(overlap),sizeof(overlap[0]),start,end,3))return 5;\n if(HandoffCodeCovered(late_overlap,sizeof(late_overlap),sizeof(late_overlap[0]),start,end,3))return 16;\n if(HandoffCodeCovered(late_same,sizeof(late_same),sizeof(late_same[0]),start,end,3))return 17;\n if(HandoffCodeCovered(misaligned,sizeof(misaligned),sizeof(misaligned[0]),start,end,3))return 18;\n if(HandoffCodeCovered(overflow,sizeof(overflow),sizeof(overflow[0]),0xfffffffffffff000ULL,0xfffffffffffff100ULL,3))return 6;\n if(HandoffCodeCovered(valid,sizeof(valid)-1,sizeof(valid[0]),start,end,3))return 7;\n if(HandoffCodeCovered(valid,sizeof(valid),0,start,end,3))return 8;\n if(HandoffCodeBounds(0x2000,0x1000,0x1fe0,0x2010,64,&start,&end))return 9;\n if(HandoffCodeBounds(0xfffffffffffff000ULL,0x2000,0x1000,0x1100,64,&start,&end))return 10;\n if(HandoffCodeBounds(0x1000,0x2000,0x2000,0x2000,64,&start,&end))return 11;\n if(HandoffCodeBounds(0x1000,0x2000,0x2000,0x2004,96,&start,&end))return 12;\n if(HandoffCodeBounds(0x1000,0x2000,0x2001,0x2004,64,&start,&end))return 13;\n if(HandoffCodeBounds(0x1000,0x2000,0x2000,0x2004,8192,&start,&end))return 14;\n if(!HandoffCodeBounds(0x1000,0x2000,0x1000,0x1004,4096,&start,&end)||start!=0x1000||end!=0x2000)return 15;\n if(!HandoffCodeDisjoint(0x1000,0x2000,0x2000,0x1000))return 19;\n if(!HandoffCodeDisjoint(0x2000,0x3000,0x1000,0x1000))return 20;\n if(HandoffCodeDisjoint(0x1000,0x2000,0x1800,0x1000))return 21;\n if(HandoffCodeDisjoint(0x1000,0x2000,0xfffffffffffff000ULL,0x2000))return 22;\n if(HandoffCodeDisjoint(0x1000,0x2000,0x3000,0))return 23;\n return 0;\n}\n'
def reference():
    path=os.getenv("DAGU_HANDOFF_REFERENCE")
    if not path:raise unittest.SkipTest("no reference")
    path=Path(path)
    return path.read_bytes(),path.with_name("DarwinBoot.c").read_bytes()
class Tests(unittest.TestCase):
    def test_source(self):
        a,c=reference()
        self.assertEqual(base.sha(base.canonical(new.entry_overlay(a))),new.S_NEW)
        self.assertEqual(base.sha(base.canonical(new.c_overlay(c))),new.C_NEW)
        updated=base.canonical(new.c_overlay(c))
        guarded=updated.index(b"  if (!HandoffCodeDisjoint")
        self.assertLess(guarded, updated.index(b"  ZeroMem ((VOID *)(UINTN)Address",guarded))
        self.assertIn(b"Address = 0;",updated[guarded:updated.index(b"  PlaceImage",guarded)])
        final_map=updated.index(b"    Status = gBS->GetMemoryMap (&MapSize, Map, &Key, &Stride, &Version);",updated.index(b"  for (Attempt = 0;"))
        coverage=updated.index(b"    if (!HandoffCodeCovered",final_map)
        self.assertLess(coverage,updated.index(b"    Status = gBS->ExitBootServices",coverage))
        for source,fn in ((a,new.entry_overlay),(c,new.c_overlay)):
            lf=base.canonical(source)
            self.assertEqual(fn(lf.replace(b"\n",b"\r\n")),fn(lf).replace(b"\n",b"\r\n"))
            with self.assertRaises(ValueError):fn(lf+b"\n// drift")
    def test_restore(self):
        a,c=reference()
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);s=root/base.REL;f=root/new.C_REL;s.parent.mkdir(parents=True)
            s.write_bytes(a);f.write_bytes(c)
            seq=[base.BASE_COMMIT+"\n","",base.BASE_COMMIT+"\n",""]
            with patch.object(base.subprocess,"check_output",side_effect=seq):
                with new.staged(root):
                    self.assertEqual(s.read_bytes(),new.entry_overlay(a));self.assertEqual(f.read_bytes(),new.c_overlay(c))
            self.assertEqual(s.read_bytes(),a);self.assertEqual(f.read_bytes(),c)
            with patch.object(base.subprocess,"check_output",side_effect=seq):
                with self.assertRaises(RuntimeError):
                    with new.staged(root):raise RuntimeError("test failure")
            self.assertEqual(s.read_bytes(),a);self.assertEqual(f.read_bytes(),c)
            self.assertFalse(s.with_name("Entry.S.handoff-original").exists())
            self.assertFalse(f.with_name("DarwinBoot.c.poc-original").exists())
    def test_c_range_helpers(self):
        _,c=reference()
        out=base.canonical(new.c_overlay(c))
        i=out.index(b"// Cover every physical cache line")
        j=out.index(b"#define READ_SYSREG",i)
        helper=out[i:j]
        if os.name=="nt":
            zig=os.environ.get("DAGU_TEST_ZIG")
            if not zig:self.skipTest("set DAGU_TEST_ZIG to run exact C test on Windows")
            cc=[zig,"cc","-target","x86_64-windows-gnu"]
        else:
            compiler=shutil.which("cc") or shutil.which("clang")
            self.assertIsNotNone(compiler,"host C compiler required")
            cc=[compiler]
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);src=root/"range.c";out=root/("range.exe" if os.name=="nt" else "range")
            src.write_bytes(PRE+helper+CASES)
            env=dict(os.environ,TEMP=td,TMP=td,TMPDIR=td)
            if os.name=="nt":
                env.update(ZIG_LOCAL_CACHE_DIR=str(root/"zigl"),ZIG_GLOBAL_CACHE_DIR=str(root/"zigg"))
            subprocess.run([*cc,str(src),"-o",str(out)],check=True,env=env)
            subprocess.run([str(out)],check=True)
    def test_binary(self):
        self.assertEqual(FUNC[:268]+FUNC[312:],PRIOR)
        pe=sample_pe(FUNC)
        self.assertEqual(v.prove(pe)["function_sha256"],v.NEW_HASH)
        extracted=v.base.pe_from_volume(v.base.fv_from_fd(v.base.boot_fd(sample_boot(sample_volume(pe)))))
        self.assertEqual(v.prove(extracted)["length"],444)
        with self.assertRaises(ValueError):v.prove(pe,True)
        guarded=sample_pe(FUNC+b"".join(x.encode("utf-16le") for x in v.GUARD_LITERALS))
        self.assertTrue(v.prove(guarded,True)["guard_literals_checked"])
        bad=bytearray(FUNC);bad[290]^=1
        for code in (PRIOR,FUNC+FUNC,FUNC+PRIOR,bytes(bad)):
            with self.assertRaises(ValueError):v.prove(sample_pe(code))
if __name__=="__main__":unittest.main()
