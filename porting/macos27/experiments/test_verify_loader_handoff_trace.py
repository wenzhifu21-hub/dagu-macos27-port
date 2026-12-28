"""Synthetic in-memory PE/FV/boot container tests. Nothing bootable is emitted."""
import gzip
import lzma
import struct
import unittest
import verify_loader_handoff_trace as v

# Independently assembled on the owner's Windows Zig clang 20.1.2, AArch64 COFF
# with no relocations; exact marker-only instruction body, not an EFI binary.
FUNC = bytes.fromhex(
    "df4f03d5e8031faa26003bd5c64c50d3870080d2e620c69ac70400d1040400b4091c40f9"
    "c90300b40a2040f90b2440f94ae101f1430300546bc100f1030300546b11099b6b090a8b"
    "5f9100f143000054684102d10ce09f520ce0bf720a0380d20d0c80d2ad1100f16c692db8"
    "c1ffff549f3f03d56e01278a6f8101912e7e0bd5ce01068bdf010feba3ffff546b01098"
    "b4a0500f161feff549f3f03d54500038b4400278a9f3f03d5247e0bd58400068b9f0005"
    "eba3ffff549f3f03d5880200b4eb0308aa0ca09452ecffbf720a0380d20d0c80d2ad1100"
    "f16c692db8c1ffff549f3f03d56e01278a6f8101912e7e0bd5ce01068bdf010feba3fff"
    "f546b01098b4a0500f161feff549f3f03d51f7508d59f3f03d5df3f03d5041038d584f"
    "87f9284f87d9284f87392041018d5df3f03d51f8708d59f3f03d5df3f03d520001fd6"
)

def sample_pe(code):
    e=0x80; opt=0xf0; raw=0x200
    p=bytearray(raw+len(code))
    p[:2]=b"MZ";struct.pack_into("<I",p,0x3c,e)
    p[e:e+4]=b"PE\0\0";struct.pack_into("<HH",p,e+4,0xaa64,1)
    struct.pack_into("<H",p,e+20,opt);struct.pack_into("<H",p,e+24,0x20b)
    s=e+24+opt;p[s:s+8]=b".text\0\0\0"
    struct.pack_into("<IIII",p,s+8,len(code),0x1000,len(code),raw)
    p[raw:]=code
    return bytes(p)

def sample_volume(pe):
    sec=(4+len(pe)).to_bytes(3,"little")+b"\x10"+pe
    h=bytearray(24);h[:16]=v.GUID_DARWINBOOT;h[18]=7
    h[20:23]=(24+len(sec)).to_bytes(3,"little")
    size=(56+len(h)+len(sec)+7)&~7
    fv=bytearray(b"\xff"*size)
    fv[:56]=b"\0"*56;fv[40:44]=b"_FVH";struct.pack_into("<Q",fv,32,size)
    struct.pack_into("<H",fv,48,56);struct.pack_into("<H",fv,52,0)
    fv[56:56+len(h)+len(sec)]=h+sec
    return bytes(fv)

def sample_boot(fv):
    compressed=lzma.compress(fv,format=lzma.FORMAT_ALONE)
    sec=(24+len(compressed)).to_bytes(3,"little")+b"\x02"+v.GUID_LZMA+struct.pack("<HH",24,1)+compressed
    fd=bytearray(b"\xff"*v.FD_SIZE);fd[128:128+len(sec)]=sec
    shim=bytearray(224);shim[56:60]=b"ARM\x64";struct.pack_into("<QQ",shim,8,0x9fc00000,len(shim)+len(fd))
    payload=gzip.compress(shim+fd)+b"\xd0\x0d\xfe\xed"
    hdr=bytearray(4096);hdr[:8]=b"ANDROID!";struct.pack_into("<I",hdr,8,len(payload))
    struct.pack_into("<II",hdr,36,4096,1)
    return bytes(hdr)+payload

class VerifyTests(unittest.TestCase):
    def test_full_firmware_container(self):
        self.assertEqual(len(FUNC),v.NEW_SIZE)
        self.assertEqual(v.digest(FUNC),v.NEW_HASH)
        self.assertEqual(v.digest(FUNC[-v.TAIL_SIZE:]),v.TAIL_HASH)
        pre=b"\x1f\x20\x03\xd5"*4
        pe=sample_pe(pre+FUNC+pre)
        raw=sample_volume(pe)
        found=v.pe_from_volume(v.fv_from_fd(v.boot_fd(sample_boot(raw))))
        self.assertEqual(found,pe)
        self.assertEqual(v.prove(found)["darwin_enter_rva"],"0x1010")

    def test_single_byte_corruption_and_duplicate_rejected(self):
        bad=bytearray(FUNC);bad[128]^=1
        for code in [bytes(bad),FUNC+FUNC,b"\x00"*320]:
            with self.assertRaises(ValueError):v.prove(sample_pe(code))

    def test_malformed_pe_and_ffs_rejected(self):
        pe=bytearray(sample_pe(FUNC));pe[0x84:0x86]=b"\x64\x86"
        with self.assertRaises(ValueError):v.prove(bytes(pe))
        f=bytearray(sample_volume(sample_pe(FUNC)));f[56:72]=b"\0"*16
        with self.assertRaises(ValueError):v.pe_from_volume(bytes(f))
        with self.assertRaises(ValueError):v.boot_fd(b"not boot")

if __name__=="__main__":
    unittest.main()
