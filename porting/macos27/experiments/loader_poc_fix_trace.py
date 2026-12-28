"""Pinned, opt-in loader-only PoC compatibility candidate; no kernel or device access."""
from pathlib import Path
from contextlib import contextmanager
import argparse, subprocess
import loader_handoff_trace as base
import loader_ic_trace as prior

C_REL=Path("drivers/DarwinBoot/DarwinBootPkg/Driver/DarwinBoot.c")
C_ORIGINAL="c69b5d21d7e0d837b1a74bd9c22ac71d473d4edf66b2e2cdb28a7784dc5a8ceb"
C_NEW="df605bf62d3b96867eb237165c4af37c0857a8d0b036b3382d0b5b2c7d7da151"
S_ORIGINAL="245cf27008908873874a951509ba56bed4212f83c1828f2663c10d5274d9cd74"
S_NEW="05659dd527c4c01061712ddfa0008b23ce3513f7ce294ef843f7873604c7b9b1"
S_EDITS=((29, 29, b'  .global ASM_PFX(DarwinEnterCodeBegin)\nASM_PFX(DarwinEnterCodeBegin):\n21:\n'), (114, 114, b"  // Clean the executing loader function's own mapped code to PoC.\n  // EFI image bounds and final memory descriptors are checked before EBS.\n  // All operations occur before the original IC/MMU/TLB handoff.\n  adr x4, 21b\n  adr x5, 22f\n  sub x5, x5, #1\n  bic x4, x4, x7\n  bic x5, x5, x7\n23:\n  dc cvac, x4\n  cmp x4, x5\n  b.eq 24f\n  add x4, x4, x6\n  b 23b\n24:\n  dsb sy\n"), (154, 154, b'22:\n  .global ASM_PFX(DarwinEnterCodeEnd)\nASM_PFX(DarwinEnterCodeEnd):\n'))
C_EDITS=((64, 64, b'extern CONST UINT8 DarwinEnterCodeBegin[];\nextern CONST UINT8 DarwinEnterCodeEnd[];\n\n// Cover every physical cache line in the verified, normally mapped loader code.\n// Only read the final EFI memory map; no boot service or descriptor modification.\nSTATIC BOOLEAN\nHandoffCodeCovered (\n  CONST EFI_MEMORY_DESCRIPTOR *Map,\n  UINTN MapSize,\n  UINTN Stride,\n  UINT64 Start,\n  UINT64 End,\n  EFI_MEMORY_TYPE ExpectedType\n  )\n{\n  UINT64 Cursor = Start;\n  if ((Map == NULL) || (Stride < sizeof (EFI_MEMORY_DESCRIPTOR)) ||\n      ((Stride & 7) != 0) || ((MapSize % Stride) != 0) || (Start >= End)) { return FALSE; }\n  while (Cursor < End) {\n    UINTN Offset;\n    UINTN Matches = 0;\n    UINT64 Next = Cursor;\n    UINT64 NextBoundary = End;\n    for (Offset = 0; Offset < MapSize; Offset += Stride) {\n      CONST EFI_MEMORY_DESCRIPTOR *Desc = (CONST EFI_MEMORY_DESCRIPTOR *)((CONST UINT8 *)Map + Offset);\n      UINT64 Base = Desc->PhysicalStart;\n      UINT64 Limit;\n      if (Desc->NumberOfPages == 0) { continue; }\n      if (((Base & (EFI_PAGE_SIZE - 1)) != 0) || (Desc->NumberOfPages > (MAX_UINT64 - Base) / EFI_PAGE_SIZE)) { return FALSE; }\n      Limit = Base + Desc->NumberOfPages * EFI_PAGE_SIZE;\n      if ((Cursor < Base) && (Base < NextBoundary)) { NextBoundary = Base; }\n      if ((Base <= Cursor) && (Cursor < Limit)) {\n        if ((Desc->Type != (UINT32)ExpectedType) || (++Matches != 1)) { return FALSE; }\n        Next = (Limit < End) ? Limit : End;\n      }\n    }\n    if ((Matches != 1) || (Next <= Cursor) || (NextBoundary < Next)) { return FALSE; }\n    Cursor = Next;\n  }\n  return TRUE;\n}\n\nSTATIC BOOLEAN\nHandoffCodeBounds (\n  UINT64 ImageBase,\n  UINT64 ImageSize,\n  UINT64 Begin,\n  UINT64 End,\n  UINT64 Line,\n  UINT64 *Start,\n  UINT64 *Limit\n  )\n{\n  UINT64 Last;\n  if ((ImageBase == 0) || (ImageSize == 0) || (ImageSize > MAX_UINT64 - ImageBase) ||\n      (Begin >= End) || ((Begin & 3) != 0) || ((End & 3) != 0) ||\n      (Line < 4) || (Line > EFI_PAGE_SIZE) || ((Line & (Line - 1)) != 0)) { return FALSE; }\n  *Start = Begin & ~(Line - 1);\n  Last = (End - 1) & ~(Line - 1);\n  if (Last > MAX_UINT64 - Line) { return FALSE; }\n  *Limit = Last + Line;\n  return (*Start >= ImageBase) && (*Limit <= ImageBase + ImageSize);\n}\n\n\nSTATIC BOOLEAN\nHandoffCodeDisjoint (UINT64 Start, UINT64 Limit, UINT64 Base, UINT64 Size)\n{\n  return (Start < Limit) && (Size != 0) && (Size <= MAX_UINT64 - Base) &&\n         ((Limit <= Base) || (Base + Size <= Start));\n}\n\n'), (1029, 1029, b'  EFI_LOADED_IMAGE_PROTOCOL       *HandoffImage;\n  UINT64                          HandoffStart;\n  UINT64                          HandoffLimit;\n  UINT64                          HandoffLine;\n  EFI_MEMORY_TYPE                 HandoffType;\n'), (1037, 1037, b'  // Query the loader\'s own image while ordinary EFI services are available.\n  HandoffImage = NULL;\n  Status = gBS->HandleProtocol (mImage, &gEfiLoadedImageProtocolGuid, (VOID **)&HandoffImage);\n  HandoffLine = 4ULL << ((READ_SYSREG (ctr_el0) >> 16) & 0xF);\n  if (EFI_ERROR (Status) || (HandoffImage == NULL) ||\n      ((HandoffImage->ImageCodeType != EfiBootServicesCode) &&\n       (HandoffImage->ImageCodeType != EfiLoaderCode) &&\n       (HandoffImage->ImageCodeType != EfiRuntimeServicesCode)) ||\n      ((UINTN)DarwinEnter != (UINTN)DarwinEnterCodeBegin) ||\n      !HandoffCodeBounds ((UINT64)(UINTN)HandoffImage->ImageBase, HandoffImage->ImageSize,\n                          (UINT64)(UINTN)DarwinEnterCodeBegin, (UINT64)(UINTN)DarwinEnterCodeEnd,\n                          HandoffLine, &HandoffStart, &HandoffLimit)) {\n    Print (L"DARWINBOOT: loader code bounds rejected; firmware retained\\n");\n    return EFI_LOAD_ERROR;\n  }\n  HandoffType = HandoffImage->ImageCodeType;\n'), (1217, 1217, b'  if (!HandoffCodeDisjoint (HandoffStart, HandoffLimit, Address, Allocated)) {\n    Print (L"DARWINBOOT: loader code overlaps allocated kernel head; firmware retained\\n");\n    // A contradictory allocation is not ours to release through FreePages.\n    Address = 0;\n    Allocated = 0;\n    Status = EFI_LOAD_ERROR;\n    goto Fail;\n  }\n'), (1370, 1370, b'  Print (L"DARWINBOOT: loader image=0x%lx+0x%lx code=0x%lx+0x%lx line=%lu type=%u\\n",\n         (UINT64)(UINTN)HandoffImage->ImageBase, (UINT64)HandoffImage->ImageSize,\n         HandoffStart, HandoffLimit - HandoffStart, HandoffLine, (UINT32)HandoffImage->ImageCodeType);\n'), (1414, 1414, b'      CpuDeadLoop ();\n    }\n    if (!HandoffCodeCovered (Map, MapSize, Stride, HandoffStart, HandoffLimit, HandoffType)) {\n      if (Attempt == 0) {\n        Print (L"DARWINBOOT: loader code descriptor mismatch; firmware retained\\n");\n        Status = EFI_LOAD_ERROR;\n        goto Fail;\n      }\n      DEBUG ((DEBUG_ERROR, "EBS FAIL(loader code coverage)\\n"));\n'))

def transform(data, original, expected, edits):
    lf=base.canonical(data)
    if base.sha(lf)!=original: raise ValueError("wrong source baseline")
    lines=lf.splitlines(keepends=True)
    for lo,hi,replacement in reversed(edits):
        lines[lo:hi]=replacement.splitlines(keepends=True)
    result=b"".join(lines)
    if base.sha(result)!=expected: raise ValueError("wrong overlay output")
    return result.replace(b"\n",b"\r\n") if b"\r\n" in data else result

def entry_overlay(data):
    return transform(prior.overlay(data), S_ORIGINAL, S_NEW, S_EDITS)

def c_overlay(data):
    return transform(data,C_ORIGINAL,C_NEW,C_EDITS)

@contextmanager
def stage_c(root):
    root=root.resolve(strict=True)
    path=root/C_REL
    if path.resolve(strict=True)!=path or not path.is_file() or path.stat().st_nlink!=1:
        raise ValueError("expected unlinked DarwinBoot.c")
    if subprocess.check_output(["git","-C",str(root),"rev-parse","HEAD"],text=True).strip()!=base.BASE_COMMIT:
        raise ValueError("unexpected framework ref")
    if subprocess.check_output(["git","-C",str(root),"status","--porcelain","--",str(C_REL)],text=True).strip():
        raise ValueError("DarwinBoot.c already changed")
    original=path.read_bytes(); modified=c_overlay(original)
    backup=path.with_name("DarwinBoot.c.poc-original")
    with backup.open("xb") as stream: stream.write(original)
    try:
        path.write_bytes(modified)
        if path.read_bytes()!=modified: raise RuntimeError("C overlay write verification failed")
        print(f"PASS staged loader C overlay: {base.sha(base.canonical(modified))}",flush=True)
        yield
    finally:
        if path.read_bytes() not in (original,modified):
            raise RuntimeError("unexpected C source; preserve original backup")
        path.write_bytes(original)
        if path.read_bytes()!=original: raise RuntimeError("C restore verification failed")
        backup.unlink()
        print("PASS restored exact DarwinBoot.c source",flush=True)

@contextmanager
def staged(root):
    with base.staged(root,entry_overlay):
        with stage_c(root):
            yield

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--framework",type=Path,required=True)
    p.add_argument("--stage-build",action="store_true")
    p.add_argument("--confirm-disposable",action="store_true")
    p.add_argument("command",nargs=argparse.REMAINDER)
    a=p.parse_args()
    print("entry overlay LF SHA256",base.sha(base.canonical(entry_overlay(base.framework_file(a.framework).read_bytes()))))
    print("C overlay LF SHA256",base.sha(base.canonical(c_overlay((a.framework/C_REL).read_bytes()))))
    if a.stage_build:
        cmd=a.command[1:] if a.command[:1]==["--"] else a.command
        if not a.confirm_disposable or not cmd: p.error("requires disposable build and command")
        with staged(a.framework): subprocess.run(cmd,check=True,cwd=a.framework.resolve())
    elif a.command or a.confirm_disposable:p.error("unexpected command")
    else:print("PASS read-only pinned overlays")
if __name__=="__main__":main()
