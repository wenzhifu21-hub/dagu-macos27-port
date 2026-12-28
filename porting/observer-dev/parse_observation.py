#!/usr/bin/env python3
"""Parse only MAPOBS records from an observed standard UEFI console log.
The descriptor version is 1 and physical pages are 4096 bytes.
No external device access. A complete valid snapshot does not certify CPU
address translations, a subsequent firmware map or OS execution.
"""
from __future__ import annotations
import argparse
import collections
import hashlib
import json
import re
from pathlib import Path

PAGE = 4096
MAX = (1 << 64) - 1
FNV_OFFSET = 0xcbf29ce484222325
FNV_PRIME = 0x100000001b3
CAP = 2048
NORMAL_MEMORY_TYPES = {1, 2, 3, 4, 5, 6, 7, 9, 10, 14, 15}
NAMES = {0:"Reserved",1:"LoaderCode",2:"LoaderData",3:"BootServicesCode",
         4:"BootServicesData",5:"RuntimeServicesCode",6:"RuntimeServicesData",
         7:"ConventionalMemory",8:"UnusableMemory",9:"ACPIReclaimMemory",
         10:"ACPIMemoryNVS",11:"MemoryMappedIO",12:"MemoryMappedIOPortSpace",
         13:"PalCode",14:"PersistentMemory",15:"UnacceptedMemoryType"}
# Memory types can extend beyond this known list; preserve numeric type.

def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def parse(data):
    # EDK2 serial console may insert CSI/OSC formatting (e.g. cursor updates).
    clean = re.sub(rb"\x1b\][^\x07]*(?:\x07|\x1b\\)", b"", data)
    clean = re.sub(rb"\x1b\[[0-?]*[ -/]*[@-~]", b"", clean)
    lines = [line.strip() for line in re.split(rb"[\r\n]+", clean)
             if b"MAPOBS " in line]
    require(not any(b"MAPOBS F " in line for line in lines), "observer reported INCOMPLETE")
    pattern_b = rb"MAPOBS B ([0-9A-F]{4}) ([0-9A-F]{8}) ([0-9A-F]{16}) ([0-9A-F]{16}) ([0-9A-F]{8})"
    pattern_d = rb"MAPOBS D ([0-9A-F]{4}) ([0-9A-F]{8}) ([0-9A-F]{16}) ([0-9A-F]{16}) ([0-9A-F]{16})"
    pattern_e = rb"MAPOBS E ([0-9A-F]{8}) ([0-9A-F]{16}) COMPLETE"
    require(len(lines) >= 3, "not a complete snapshot")
    first = re.fullmatch(pattern_b, lines[0])
    final = re.fullmatch(pattern_e, lines[-1])
    require(first is not None and final is not None, "missing or invalid boundary records")
    schema, count, stride, size, version = (int(x,16) for x in first.groups())
    n_end, reported_hash = (int(x,16) for x in final.groups())
    require(schema == 1 and version == 1 and 1 <= count <= CAP and count == n_end
            and len(lines) == count+2 and stride >= 40 and stride % 8 == 0
            and size == stride * count and size <= 256*1024,
            "snapshot dimension/count mismatch")
    check = FNV_OFFSET
    desc = []
    totals = collections.Counter()
    for idx, line in enumerate(lines[1:-1]):
        item = re.fullmatch(pattern_d,line)
        require(item is not None, "unexpected descriptor syntax")
        i, typ, start, pages, attr = (int(x,16) for x in item.groups())
        require(i == idx, "duplicate, out-of-order or missing descriptor index")
        for value in (i,typ,start,pages,attr):
            for byte in value.to_bytes(8,"little"):
                check = ((check ^ byte) * FNV_PRIME) & MAX
        require(start % PAGE == 0 and pages > 0 and pages <= (MAX-start)//PAGE,
                "descriptor has invalid physical extent")
        size_bytes = pages*PAGE
        desc.append({"index": i, "type": typ, "type_name": NAMES.get(typ,"Other"),
                     "physical_start": start, "number_of_pages": pages,
                     "bytes": size_bytes, "attribute": attr})
        totals[typ] += size_bytes
    require(check == reported_hash, "descriptor checksum differs")
    ordered=sorted(desc,key=lambda d:d["physical_start"])
    for a,b in zip(ordered,ordered[1:]):
        require(a["physical_start"] + a["bytes"] <= b["physical_start"],
                "overlapping reported physical descriptor extents")
    return {"schema":schema,"descriptor_version":version,"descriptor_size":stride,
            "map_bytes":size,"descriptor_count":count,"transport_checksum":f"{check:016x}",
            "complete":True, "serial_sha256":hashlib.sha256(data).hexdigest(),
            "descriptor_bytes_by_type": {str(k):v for k,v in sorted(totals.items())},
            "ordinary_os_ram_categories_bytes":sum(totals[t] for t in NORMAL_MEMORY_TYPES),
            "descriptors":desc,
            "scope":"complete reported EFI snapshot only; no CPU mapping or post-EBS/OS assertion"}


if __name__ == "__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("serial_log",type=Path)
    args=ap.parse_args()
    try:
        print(json.dumps(parse(args.serial_log.read_bytes()),indent=2))
    except ValueError as exc:
        ap.exit(1,f"FAIL map observation: {exc}\n")
