# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Diagnostic overlays for the two pinned dagu firmware sources, never applied in place.

Cells 0 and 1 belong to BootShim. White cells mean the named point was
reached. A red cell with a dark X means a checked error, not a timeout.
2  SecEntry, after disabling the data cache
3  InitializeMemory succeeded
4  PlatformPeim succeeded
5  FV decompressed, about to call LoadDxeCoreFromFv
6  UniXNURamDiskDxeEntry
7  Entry HOB and FDT header accepted
8  Initrd located and packed UNXNFAT1 geometry accepted
9  First chunk decoded
10 BlockIO protocol installed (also possible for raw fallback, with 8 red)

A missing cell is inconclusive. Preserve the first 192 rows through SEC.
GOP, the boot logo and the menu can still overwrite earlier marks.
"""

from hashlib import sha256

SEC_SHA = '0068a267ea3ee08b44c602411b0e3e28269b345adc3e36929ee7aef4a403c37a'
RAM_FIXED_SHA = '9c18599a88d54524317dae66c971ac78000d1e0ccb48956877546a0009036fe3'

# AArch64 CLANGPDB. Before MemoryPeim the SEC data cache is disabled. After
# MemoryPeim the dagu splash is identity mapped WRITE_THROUGH_XN. Do not
# change cache policy or issue cache maintenance against unowned memory.
PAINTER = r'''
STATIC
__attribute__((noinline))
VOID
DaguTraceStage (UINT32 Index, UINT32 Failed)
{
  volatile UINT32 *Pixels;
  UINT32 X;
  UINT32 Y;
  UINT32 Color;

  if ((Index < 2U) || (Index > 10U)) {
    return;
  }
  Pixels = (volatile UINT32 *)(UINTN)0x9C000000ULL;
  for (Y = 0; Y < 96U; ++Y) {
    for (X = 0; X < 96U; ++X) {
      Color = 0x00FFFFFFU;
      if (Failed != 0U) {
        Color = (((X + 5U >= Y) && (Y + 5U >= X)) ||
                 ((X + Y >= 90U) && (X + Y <= 100U))) ? 0U : 0x00FF0000U;
      }
      Pixels[(96U + Y) * 1600U + 64U + 128U * Index + X] = Color;
    }
  }
  __asm__ __volatile__ ("dsb sy" ::: "memory");
}
'''


def _overlay(data, digest, header, changes):
    crlf = b'\r\n' in data
    lf = data.replace(b'\r\n', b'\n')
    if ((crlf and data != lf.replace(b'\n', b'\r\n')) or sha256(lf).hexdigest() != digest):
        raise ValueError('unexpected trace source or order (apply fix_chunk_cache before trace_ram)')
    text = lf.decode('utf-8')
    for anchor, replacement in [(header, header + '\n' + PAINTER), *changes]:
        if text.count(anchor) != 1:
            raise ValueError('missing or ambiguous trace anchor: ' + anchor)
        text = text.replace(anchor, replacement)
    out = text.encode('utf-8')
    return out.replace(b'\n', b'\r\n') if crlf else out


def _mark(index, failed=0, indent=2):
    return ' ' * indent + f'DaguTraceStage ({index}U, {failed}U);'


def _checked(call, index, *, success=True):
    block = f'  Status = {call};\n  if (EFI_ERROR (Status)) {{\n    return;\n  }}'
    marked = block.replace('    return;', _mark(index, 1, 4) + '\n    return;')
    if success:
        marked += '\n' + _mark(index)
    return block, marked


def trace_sec(data: bytes) -> bytes:
    changes = [
        # The pinned board enables logging in RELEASE. Its "Display Reserved"
        # mapping extends beyond the DT's splash into dfps_data_region.
        # Clear only visible rows below the checkpoints on the known panel.
        ('''  if (FrameBufferRegion.Address != 0 && FrameBufferRegion.Length != 0) {
    ZeroMem ((VOID *)FrameBufferRegion.Address, FrameBufferRegion.Length);
  }''', '''  if ((FrameBufferRegion.Address == 0x9C000000ULL) &&
      (FrameBufferRegion.Length >= 2560U * 1600U * 4U)) {
    ZeroMem ((VOID *)(UINTN)(0x9C000000ULL + 192U * 1600U * 4U), (2560U - 192U) * 1600U * 4U);
  }'''),
        ('  ArmDisableDataCache ();', '  ArmDisableDataCache ();\n' + _mark(2)),
        _checked('SerialPortInitialize ()', 2, success=False),
        _checked('InitializeMemory ()', 3),
        _checked('PlatformPeim ()', 4),
        ('  Status = LoadDxeCoreFromFv (NULL, 0);', _mark(5) + '\n  Status = LoadDxeCoreFromFv (NULL, 0);'),
    ]
    for operation in ('Decompress FV', 'Load DXE Core'):
        anchor = f'    DEBUG ((EFI_D_ERROR, "Failed to {operation}!'
        changes.append((anchor, _mark(5, 1, 4) + '\n' + anchor))
    return _overlay(data, SEC_SHA, '#include "Sec.h"', changes)


def trace_ram(data: bytes) -> bytes:
    changes = []
    for anchor, index in [
        ('  Hob = GetFirstGuidHob (&mEntryArgHobGuid);', 6),
        ('  PublishInitrd ((VOID *)(UINTN)Dtb);', 7),
        ('    Status = gBS->LocateProtocol (&gEfiDecompressProtocolGuid', 8),
        ('    DEBUG ((DEBUG_ERROR, "UNIXNURAMDISK: packed %lu decoded', 9),
    ]:
        changes.append((anchor, _mark(index, indent=len(anchor) - len(anchor.lstrip())) + '\n' + anchor))

    for anchor, index in [
        ('  if (Hob == NULL) {', 7),
        ('  if (GET_GUID_HOB_DATA_SIZE (Hob) < sizeof (UINT64)) {', 7),
        ('  if ((Dtb == 0) || ((Dtb & 3) != 0) || (FdtCheckHeader ((VOID *)(UINTN)Dtb) != 0)) {', 7),
        ('  if (End <= Start) {', 8),
        ('    if (mChunkCache == NULL) {', 9),
    ]:
        changes.append((anchor, anchor + '\n' + _mark(index, 1, len(anchor) - len(anchor.lstrip()) + 2)))

    for message, index in [('no initrd in mailbox', 8), ('invalid packed geometry', 8),
                           ('decompressor %r', 9), ('first packed chunk %r', 9)]:
        anchor = '      DEBUG ((DEBUG_ERROR, "UNIXNURAMDISK: ' + message
        changes.append((anchor, _mark(index, 1, 6) + '\n' + anchor))

    # Raw fallback is legal upstream. Preserve it, but never report it as
    # a decoded dagu payload or hide its subsequent BlockIO status.
    anchor = '  }\n\n  //\n  // The bootloader does not always end'
    changes.append((anchor, '  } else {\n' + _mark(8, 1, 4) + '\n' + anchor))
    anchor = '  DEBUG ((DEBUG_ERROR, "UNIXNURAMDISK: initrd block device'
    changes.append((anchor, '  DaguTraceStage (10U, EFI_ERROR (Status) ? 1U : 0U);\n' + anchor))
    return _overlay(data, RAM_FIXED_SHA, '#include <Protocol/Decompress.h>', changes)
