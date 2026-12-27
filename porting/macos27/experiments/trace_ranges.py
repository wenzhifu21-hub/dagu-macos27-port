# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Bound the early dagu DXE handoff in a diagnostic source copy only.

UniXNURamDiskDxe runs before RamManagerDxe in this APRIORI experiment.
The memory size in the input DTB is not evidence of an active mapping.
Only the identity-mapped, reserved Dagu Ram Tail can hold this handoff.
"""
from hashlib import sha256


TRACED_RAM_SHA256 = '4aa03242f87e4e06c649b568cc7b667f115ce6332d729a056ff4ed5db2130563'

GUARDS = '''STATIC
BOOLEAN
DaguRamRange (IN UINT64 Base, IN UINT64 Size)
{
  // daguPkg/Library/MemoryMapLib: Dagu Ram Tail, end exclusive.
  return (Base >= 0xA0000000ULL) && (Base < 0xBB000000ULL) &&
         (Size != 0) && (Size <= 0xBB000000ULL - Base);
}

STATIC
BOOLEAN
DaguFdtRange (IN UINT64 Base)
{
  UINT32 Size;

  // Cover the complete v17 header before reading its big-endian totalsize.
  if (((Base & 3U) != 0) || !DaguRamRange (Base, 40U)) {
    return FALSE;
  }
  Size = FdtTotalSize ((VOID *)(UINTN)Base);
  return (Size >= 40U) && DaguRamRange (Base, Size);
}

'''


def guard_ram(data: bytes) -> bytes:
    """Apply once after trace_ram(fix_chunk_cache(source)), preserving EOLs."""
    lf = data.replace(b'\r\n', b'\n')
    crlf = b'\r\n' in data
    if ((crlf and data != lf.replace(b'\n', b'\r\n')) or
            sha256(lf).hexdigest() != TRACED_RAM_SHA256):
        raise ValueError('expected pinned trace_ram output before dagu range checks')

    start = 'STATIC\nVOID\nPublishInitrd ('
    changes = [
        (start, GUARDS + start),
        ('  if ((Dtb == 0) || ((Dtb & 3) != 0) || (FdtCheckHeader ((VOID *)(UINTN)Dtb) != 0)) {',
         '  if (!DaguFdtRange (Dtb) || (FdtCheckHeader ((VOID *)(UINTN)Dtb) != 0)) {'),
        # Use the same mailbox values for checking, probing and publishing.
        ('  CONST UINT64 *Mailbox = (CONST UINT64 *)(UINTN)0xA70FF000ULL;',
         '''  UINT64      Mailbox[3];

  CopyMem (Mailbox, (CONST VOID *)(UINTN)0xA70FF000ULL, sizeof (Mailbox));'''),
        ('      (Mailbox[1] <= MAX_UINT64 - Mailbox[2]) &&',
         '      DaguRamRange (Mailbox[1], Mailbox[2]) &&'),
        ('  if (End <= Start) {',
         '  if ((End <= Start) || !DaguRamRange (Start, End - Start)) {'),
        ('UNIXNURAMDISK: empty initrd ', 'UNIXNURAMDISK: empty or unmapped initrd '),
        # Only raw fallback can reach this branch. Packed logical size is
        # sector-aligned and may legitimately exceed the mapped *source* size.
        ('    mLogicalBytes = Rounded;',
         '''    // Raw fallback already marked stage 8 failed. Bound its last block too.
    if (!DaguRamRange (Start, Rounded)) {
      return;
    }
    mLogicalBytes = Rounded;'''),
    ]
    source = lf.decode('utf-8')
    for anchor, replacement in changes:
        if source.count(anchor) != 1:
            raise ValueError('missing or ambiguous dagu RAM range anchor: ' + anchor)
        source = source.replace(anchor, replacement)
    out = source.encode('utf-8')
    return out.replace(b'\n', b'\r\n') if crlf else out
