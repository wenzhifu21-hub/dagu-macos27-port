#!/usr/bin/env python3
"""Read complete, manually paginated MAPOBS output, from raw console or
manually transcribed complete page records. Reject partial/cancelled sessions,
page loss, mixed snapshots, conflicting copies and premature finish.
Uses the previously verified streaming-record checksum/parser without changing it.
"""
from __future__ import annotations
import argparse, json, re
from pathlib import Path
from parse_observation import parse,require

P=r"MAPOBS P ([0-9A-F]{4})/([0-9A-F]{4}) ([0-9A-F]{4})-([0-9A-F]{4}) COUNT=([0-9A-F]{4}) HASH=([0-9A-F]{16})"
B=r"MAPOBS B 0001 ([0-9A-F]{8}) ([0-9A-F]{16}) ([0-9A-F]{16}) ([0-9A-F]{8})"
D=r"MAPOBS D ([0-9A-F]{4}) ([0-9A-F]{8}) ([0-9A-F]{16}) ([0-9A-F]{16}) ([0-9A-F]{16})"
E=r"MAPOBS E ([0-9A-F]{8}) ([0-9A-F]{16}) COMPLETE Q RETURN"

NEXT="MAPOBS V N next | P prev | Q cancel"
LAST="MAPOBS V P prev | F acknowledge finish | Q cancel"

def verify(data:bytes)->dict:
    clean=re.sub(rb"\x1b\][^\x07]*(?:\x07|\x1b\\)",b"",data)
    clean=re.sub(rb"\x1b\[[0-?]*[ -/]*[@-~]",b"",clean)
    lines=[x.strip().decode("ascii") for x in re.split(rb"[\r\n]+",clean) if b"MAPOBS " in x]
    require(lines and not any(x.startswith("MAPOBS F ") for x in lines),"incomplete/cancelled observer")
    pages={}
    shared=None
    first_b=None
    last_e=None
    i=0
    last_number=None
    while i<len(lines):
        e=re.fullmatch(E,lines[i])
        if e:
            require(i==len(lines)-1 and shared is not None and last_number==shared[0],"premature/misplaced completion")
            n,h=(int(x,16) for x in e.groups())
            require((n,h)==shared[1:],"trailer count/hash mismatch")
            last_e=lines[i].removesuffix(" Q RETURN")
            i+=1
            break
        m=re.fullmatch(P,lines[i])
        require(m is not None,"unexpected page header/output")
        page,total,first,last,count,h=(int(x,16) for x in m.groups())
        require(1<=page<=total<=2048 and 1<=count<=2048 and 0<=first<=last<count,
                "invalid page or descriptor bounds")
        common=(total,count,h)
        if shared is None:shared=common
        else:require(shared==common,"mixed snapshots or inconsistent metadata")
        require(i+1<len(lines),"missing page B")
        b=lines[i+1]
        bmatch=re.fullmatch(B,b)
        require(bmatch is not None and int(bmatch[1],16)==count,"invalid page B")
        if first_b is None:first_b=b
        else:require(first_b==b,"different capture geometry repeated")
        desc=[]
        for idx in range(first,last+1):
            pos=i+2+(idx-first)
            require(pos<len(lines),"truncated descriptor")
            dm=re.fullmatch(D,lines[pos])
            require(dm is not None and int(dm[1],16)==idx,"invalid, missing or reordered descriptor")
            desc.append(lines[pos])
        footer_pos=i+2+len(desc)
        require(footer_pos<len(lines) and lines[footer_pos]==(LAST if page==total else NEXT),
                "missing/wrong page footer")
        record=(first,last,tuple(desc))
        if page in pages:require(pages[page]==record,"conflicting repeated page")
        else:pages[page]=record
        last_number=page
        i=footer_pos+1
    require(last_e is not None and shared is not None,"no explicitly acknowledged final marker")
    total,count,_=shared
    require(set(pages)==set(range(1,total+1)),"some pages were not captured")
    cursor=0
    rows=[]
    for page in range(1,total+1):
        first,last,desc=pages[page]
        require(first==cursor,"page ranges overlap or omit descriptors")
        rows.extend(desc)
        cursor=last+1
    require(cursor==count,"incomplete page partition")
    # Preserve original checksum and descriptor physical validation semantics.
    original=("\n".join([first_b,*rows,last_e])+"\n").encode("ascii")
    result=parse(original)
    from hashlib import sha256
    result["reassembled_stream_sha256"]=result.pop("serial_sha256")
    result["paged_capture_sha256"]=sha256(data).hexdigest()
    result["observed_pages"]=total
    result["scope"]="complete paged snapshot capture only; no CPU mappings, post-EBS or OS execution assertion"
    return result

if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument("capture",type=Path);args=ap.parse_args()
    try:print(json.dumps(verify(args.capture.read_bytes()),indent=2))
    except (ValueError,UnicodeError) as exc:ap.exit(1,f"FAIL paged capture: {exc}\n")
