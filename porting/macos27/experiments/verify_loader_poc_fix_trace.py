"""Read-only linked loader function check; no XNU or hardware claim."""
import argparse
from pathlib import Path
import verify_loader_handoff_trace as base
import verify_loader_ic_trace as prior
NEW_SIZE=444
NEW_HASH="8b584cd926dab52466e8bf6901b50bb563c1189fd2fd6a7184cffd0a2ef30223"
INSERT_HASH="c68d9ce23e2a2fa0291f54bf2d17dae9dee6f5914af0fcdc7ce70b54459596e9"
GUARD_LITERALS=(
    "DARWINBOOT: loader code bounds rejected; firmware retained",
    "DARWINBOOT: loader code descriptor mismatch; firmware retained",
    "DARWINBOOT: loader code overlaps allocated kernel head; firmware retained",
)
def prove(pe, require_guard_literals=False):
    va,code=base.text_from_pe(pe)
    at=base.matches(code,NEW_SIZE,NEW_HASH)
    base.need(len(at)==1,"expected exactly one 444B loader function")
    for length,digest in [(prior.NEW_SIZE,prior.NEW_HASH),(base.NEW_SIZE,base.NEW_HASH),(base.OLD_SIZE,base.OLD_HASH)]:
        base.need(not base.matches(code,length,digest),"old complete function unexpectedly present")
    f=code[at[0]:at[0]+NEW_SIZE]
    base.need(base.digest(f[268:312])==INSERT_HASH,"self-clean insertion mismatch")
    base.need(base.digest(f[:268]+f[312:])==prior.NEW_HASH,"original 400B not preserved")
    if require_guard_literals:
        for s in GUARD_LITERALS:
            base.need(s.encode("utf-16le") in pe,"compiled guard message missing: "+s)
    return dict(pe_sha256=base.digest(pe),darwin_enter_rva=hex(va+at[0]),length=NEW_SIZE,function_sha256=NEW_HASH,insert_sha256=INSERT_HASH,prior_body_sha256=prior.NEW_HASH,guard_literals_checked=require_guard_literals)
def main():
    p=argparse.ArgumentParser(description=__doc__)
    g=p.add_mutually_exclusive_group(required=True);g.add_argument("--boot",type=Path);g.add_argument("--pe",type=Path)
    a=p.parse_args()
    pe=a.pe.read_bytes() if a.pe else base.pe_from_volume(base.fv_from_fd(base.boot_fd(a.boot.read_bytes())))
    for k,v in prove(pe,bool(a.boot)).items():print(f"{k}: {v}")
    print("PASS exact loader-only PoC candidate; no claim about device or cause")
if __name__=="__main__":main()
