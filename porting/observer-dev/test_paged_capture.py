#!/usr/bin/env python3
# Pure synthetic input. No board coordinates, real descriptors or EFI access.
from parse_paged_capture import verify, NEXT, LAST
from parse_observation import FNV_OFFSET,FNV_PRIME,MAX

COUNT=78;STRIDE=48;PER=20;PAGES=4
fnv=FNV_OFFSET
rows=[]
for i in range(COUNT):
    # Abstract pages separated by one page to exercise non-overlap.
    fields=(i,7,0x10000+i*8192,1,8)
    for v in fields:
        for byte in v.to_bytes(8,"little"):
            fnv=((fnv^byte)*FNV_PRIME)&MAX
    rows.append("MAPOBS D %04X %08X %016X %016X %016X"%fields)
header=f"MAPOBS B 0001 {COUNT:08X} {STRIDE:016X} {COUNT*STRIDE:016X} 00000001"
def page(p):
    f=(p-1)*PER;l=min(f+PER,COUNT)-1
    return [f"MAPOBS P {p:04X}/{PAGES:04X} {f:04X}-{l:04X} COUNT={COUNT:04X} HASH={fnv:016X}",
            header,*rows[f:l+1],LAST if p==PAGES else NEXT]
end=f"MAPOBS E {COUNT:08X} {fnv:016X} COMPLETE Q RETURN"
def encode(lines):return ("\r\n".join(lines)+"\r\n").encode()
def capture(seq):return [x for p in seq for x in page(p)]+[end]
assert verify(encode(capture([1,2,3,4])))["descriptor_count"]==COUNT
assert verify(encode(capture([1,2,1,2,3,4])))["observed_pages"]==4
print("PASS complete 4-page capture and identical backward/forward page revisits")

def reject(name,lines):
    try:verify(encode(lines))
    except ValueError as exc:print("PASS reject",name,":",exc)
    else:raise AssertionError("accepted "+name)
original=capture([1,2,3,4])
reject("missing page",capture([1,3,4]))
reject("no manual final acknowledgment",original[:-1])
reject("cancelled",original[:-1]+["MAPOBS F 8000000000000015 0000000000000EA0 INCOMPLETE"])
reject("early final marker",capture([1,2]))
broken=capture([1,2,1,2,3,4]); pos=broken.index(page(1)[2],len(page(1))+len(page(2)))
broken[pos]=broken[pos].replace("0000000000010000","0000000000100000",1)
assert broken[pos]!=page(1)[2]
reject("conflicting revisited page",broken)
reject("missing descriptor",original[:2]+original[3:])
reject("bad trailer checksum",original[:-1]+[end.replace(f"{fnv:016X}","0000000000000000")])
reject("missing footer",original[:len(page(1))-1]+original[len(page(1)):])
mixed=original.copy();mixed[len(page(1))]=mixed[len(page(1))].replace(f"{fnv:016X}","0000000000000000")
reject("mixed snapshot",mixed)
print("PASS 11 synthetic positive/negative capture cases; no actual hardware input")
