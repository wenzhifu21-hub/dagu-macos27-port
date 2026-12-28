"""Prove the exact reviewed DarwinEnter diagnostic function is in an AArch64 PE.

Read-only inspection of a firmware-only boot container or an extracted
DarwinBoot EFI PE; does not inspect or modify any macOS kernel or device.
Existing ram_firmware.py checks remain required before this extra check.
"""
from __future__ import annotations

import argparse
import hashlib
import lzma
from pathlib import Path
import re
import struct
import uuid
import zlib

FD_SIZE = 3 << 20
GUID_LZMA = uuid.UUID("EE4E5898-3914-4259-9D6E-DC7BD79403CF").bytes_le
GUID_DARWINBOOT = uuid.UUID("1B64AF87-8415-4B57-9B16-680D70913B9F").bytes_le
OLD_SIZE = 224
OLD_HASH = "4ff82819bf7d78cb7ff32eaef80160e635bede98c4ccf09a9849a526c59ec0dd"
NEW_SIZE = 320
NEW_HASH = "b22bd202028a05a90151a8dd8164c7a0763eeeae9dbc662067e9df2eaee1fb88"
TAIL_SIZE = 52
TAIL_HASH = "259f9ec97cc7479bb417f94f6249028c815f8b572fa4a377a5a00792561b425a"

def need(ok, why):
    if not ok:
        raise ValueError(why)

def u16(a, p):
    need(0 <= p <= len(a)-2, "short u16")
    return struct.unpack_from("<H", a, p)[0]

def u32(a, p):
    need(0 <= p <= len(a)-4, "short u32")
    return struct.unpack_from("<I", a, p)[0]

def u64(a, p):
    need(0 <= p <= len(a)-8, "short u64")
    return struct.unpack_from("<Q", a, p)[0]

def digest(a):
    return hashlib.sha256(a).hexdigest()

def boot_fd(boot):
    need(boot[:8] == b"ANDROID!" and u32(boot,36)==4096 and u32(boot,40)==1,"expected Android v1")
    n=u32(boot,8)
    need(0<n<=8<<20 and len(boot)>=4096+n,"bad compressed transport size")
    d=zlib.decompressobj(31)
    image=d.decompress(boot[4096:4096+n],FD_SIZE+1048576)
    need(d.eof and FD_SIZE<len(image)<FD_SIZE+1048576 and d.unused_data[:4]==b"\xd0\x0d\xfe\xed","bad gzip/FD/FDT")
    need(image[56:60]==b"ARM\x64" and u64(image,8)==0x9fc00000 and u64(image,16)==len(image),"unexpected shim header")
    return image[-FD_SIZE:]

def fv_from_fd(fd):
    need(len(fd)==FD_SIZE,"invalid FD length")
    sections=[]
    for m in re.finditer(re.escape(GUID_LZMA),fd):
        i=m.start()
        if i<4 or i+20>len(fd) or fd[i-1]!=2:continue
        start=i-4;size=int.from_bytes(fd[start:i-1],"little")
        off=u16(fd,i+16);attrs=u16(fd,i+18)
        if 24<=off<size<=len(fd)-start and attrs&1:
            sections.append(fd[start+off:start+size])
    need(len(sections)==1,"expected one LZMA-guided FVMAIN")
    z=lzma.LZMADecompressor(format=lzma.FORMAT_ALONE,memlimit=128<<20)
    raw=z.decompress(sections[0],max_length=32<<20)
    need(z.eof and len(raw)<32<<20,"oversized or incomplete FVMAIN")
    return raw

def pe_from_volume(raw):
    pos=raw.find(b"_FVH",40)
    need(40<=pos<=65576,"missing FVMAIN header")
    base=pos-40;size=u64(raw,base+32);header=u16(raw,base+48);ext=u16(raw,base+52)
    need(56<=header<size<=len(raw)-base,"invalid FV geometry")
    start=header
    if ext:
        need(ext+20<=size,"short FV extension")
        start=max(start,ext+u32(raw,base+ext+16))
    cur=(start+7)&~7
    drivers=[]
    while cur+24<=size:
        a=base+cur;h=raw[a:a+24]
        if h==b"\xff"*24:break
        n=int.from_bytes(h[20:23],"little");hs=24
        if h[19]&1:
            n=u64(raw,a+24);hs=32
        need(hs<=n<=size-cur,"invalid FFS file")
        if h[:16]==GUID_DARWINBOOT and h[18]!=0xf0:
            end=a+n;p=a+hs; sections=[]
            while p+4<=end:
                q=int.from_bytes(raw[p:p+3],"little");typ=raw[p+3];sh=4
                if q==0xffffff:q=u32(raw,p+4);sh=8
                need(sh<=q<=end-p,"bad DarwinBoot section")
                if typ==0x10:sections.append(raw[p+sh:p+q])
                p=a+((p-a+q+3)&~3)
            need(len(sections)==1,"expected one direct PE32 section in DarwinBoot")
            drivers.append(sections[0])
        cur=(cur+n+7)&~7
    need(len(drivers)==1,"expected one DarwinBoot FFS file")
    return drivers[0]

def text_from_pe(pe):
    need(pe[:2]==b"MZ","expected PE file")
    e=u32(pe,0x3c)
    need(e+24<=len(pe) and pe[e:e+4]==b"PE\0\0" and u16(pe,e+4)==0xaa64,"expected AArch64 PE")
    ns=u16(pe,e+6);opt=u16(pe,e+20)
    need(ns>0 and opt>=2 and u16(pe,e+24)==0x20b,"expected PE32+")
    sections=[]
    for i in range(ns):
        s=e+24+opt+i*40
        need(s+40<=len(pe),"short PE section header")
        if pe[s:s+8].rstrip(b"\0")!=b".text":continue
        vs,va,rs,rp=struct.unpack_from("<IIII",pe,s+8)
        need(vs>0 and rs>0 and rp+rs<=len(pe),"bad .text extent")
        sections.append((va,pe[rp:rp+min(vs,rs)]))
    need(len(sections)==1,"expected one .text section")
    return sections[0]

def matches(code,size,hexdigest):
    return [p for p in range(0,len(code)-size+1,4) if digest(code[p:p+size])==hexdigest]

def prove(pe):
    va,code=text_from_pe(pe)
    found=matches(code,NEW_SIZE,NEW_HASH)
    need(len(found)==1,f"expected one exact diagnostic DarwinEnter, found {len(found)}")
    need(not matches(code,OLD_SIZE,OLD_HASH),"old unmarked DarwinEnter also present")
    offset=found[0]
    need(digest(code[offset+NEW_SIZE-TAIL_SIZE:offset+NEW_SIZE])==TAIL_HASH,"unexpected MMU/branch tail")
    return {"pe_sha256":digest(pe),"text_rva":hex(va),"darwin_enter_rva":hex(va+offset),
            "length":NEW_SIZE,"function_sha256":NEW_HASH,"unchanged_tail_sha256":TAIL_HASH}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    g=p.add_mutually_exclusive_group(required=True)
    g.add_argument("--boot",type=Path);g.add_argument("--pe",type=Path)
    a=p.parse_args()
    pe=a.pe.read_bytes() if a.pe else pe_from_volume(fv_from_fd(boot_fd(a.boot.read_bytes())))
    for k,v in prove(pe).items():print(f"{k}: {v}")
    print("PASS exact loader-only diagnostic function; no claim about kernel or device")

if __name__=="__main__":
    main()
