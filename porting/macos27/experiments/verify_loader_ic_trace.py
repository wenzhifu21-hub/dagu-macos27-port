"""Read-only verification of three-marker DarwinEnter, not proof of device execution."""
import argparse
from pathlib import Path
import verify_loader_handoff_trace as base

NEW_SIZE=400
NEW_HASH="295d2a7956cc677215ea339d2e376bf8a4b5aacb763bd6f8d444751ab73ebaa9"
INSERT_SIZE=80
INSERT_HASH="e04e66d3446bb03470059d28879c63361a8c66a7ebb340e247af929ceaa40d33"
MMU_HASH="5e8b88d1b473fa030228d9e76becbfeaee4a294bfbffb4f86c09f3d495b38436"

def prove(pe):
    va,code=base.text_from_pe(pe)
    matches=base.matches(code,NEW_SIZE,NEW_HASH)
    base.need(len(matches)==1,"expected exactly one three-marker DarwinEnter")
    base.need(not base.matches(code,base.NEW_SIZE,base.NEW_HASH),"two-marker function unexpectedly present")
    base.need(not base.matches(code,base.OLD_SIZE,base.OLD_HASH),"unmarked function unexpectedly present")
    at=matches[0]
    f=code[at:at+NEW_SIZE]
    before,insert,after=f[:280],f[280:360],f[360:]
    base.need(len(insert)==INSERT_SIZE and base.digest(insert)==INSERT_HASH,"unexpected inserted code")
    base.need(base.digest(before+after)==base.NEW_HASH,"original two-marker body not preserved")
    base.need(base.digest(after)==MMU_HASH,"original MMU/branch continuation not preserved")
    base.need(base.digest(before[-12:]+after)==base.TAIL_HASH,"original cache/MMU/branch tail not preserved")
    return dict(pe_sha256=base.digest(pe),darwin_enter_rva=hex(va+at),length=len(f),function_sha256=NEW_HASH,insert_sha256=INSERT_HASH,prior_body_sha256=base.NEW_HASH,unchanged_tail_sha256=base.TAIL_HASH)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    g=p.add_mutually_exclusive_group(required=True)
    g.add_argument("--boot",type=Path);g.add_argument("--pe",type=Path)
    a=p.parse_args()
    pe=a.pe.read_bytes() if a.pe else base.pe_from_volume(base.fv_from_fd(base.boot_fd(a.boot.read_bytes())))
    for k,v in prove(pe).items(): print(f"{k}: {v}")
    print("PASS exact three-marker diagnostic function; no claim about kernel or device")
if __name__=="__main__":main()
