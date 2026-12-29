/* SPDX-License-Identifier: BSD-2-Clause-Patent
 * Boot CPU and a single UEFI map snapshot. No allocations, page table
 * inspection, or probing of physical addresses contained in descriptors.
 */
#ifndef DAGU_SNAPSHOT_H
#define DAGU_SNAPSHOT_H

#include <Uefi.h>

#define MAP_CAPACITY (128U * 1024U)
#define MAX_ROWS 512U
#define FLOOR_PA 0xc0000000ULL
#define BLOCK_BYTES 0x2000000ULL
#define LINK_OFFSET 0x1004000ULL
#define V6_BASE (FLOOR_PA + LINK_OFFSET)
#define WINDOW_BYTES 0x180000000ULL
#define V6_USED 0xb2c4000ULL
#define SLOT_COUNT 64U
#define FOUR_GIB 0x100000000ULL

/* The only table this build passes to the loader's helpers is a locally
 * aligned array of UINT64, never an ADT or physical memory. */
STATIC UINT64 ReadUnaligned64 (CONST UINT64 *P) { return *P; }
STATIC UINT64 WriteUnaligned64 (UINT64 *P, UINT64 V) { return *P = V; }
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wunused-function"
#include "MemoryWindow.h"
#pragma clang diagnostic pop

#define V6_HEAD (V6_USED + DARWIN_WINDOW_RESERVE (WINDOW_BYTES))
_Static_assert (V6_HEAD == 0x112c4000ULL, "v6 head changed");

typedef struct {
  UINT64 El;
  UINT64 Midr;
  UINT64 Isar1;
  UINT64 Isar2;
  UINT64 Mmfr0;
  UINT64 Counter;
} CPU_SNAPSHOT;

typedef enum {
  IdNo, IdYes, IdUnknown
} FEATURE;

STATIC FEATURE
AuthField (CONST CPU_SNAPSHOT *C, BOOLEAN Generic)
{
  UINTN Max = Generic ? 1 : 6;
  UINTN A = (C->Isar1 >> (Generic ? 24 : 4)) & 15;
  UINTN B = (C->Isar1 >> (Generic ? 28 : 8)) & 15;
  UINTN D = (C->Isar2 >> (Generic ? 8 : 12)) & 15;
  /* Do not turn unknown or contradictory ID encodings into a positive. */
  if (A > Max || B > Max || D > Max || ((A != 0) + (B != 0) + (D != 0)) > 1)
    return IdUnknown;
  return (A | B | D) ? IdYes : IdNo;
}

STATIC FEATURE
PageField (CONST CPU_SNAPSHOT *C, BOOLEAN Sixteen)
{
  UINTN T = (C->Mmfr0 >> (Sixteen ? 20 : 28)) & 15;
  if (Sixteen)
    return T == 0 ? IdNo : (T <= 2 ? IdYes : IdUnknown);
  return T == 15 ? IdNo : (T <= 1 ? IdYes : IdUnknown);
}

typedef struct {
  UINT64 Start;
  UINT64 End;
  UINT64 Bytes;
} BAND;

typedef struct {
  UINTN Count;
  BAND Low;
  BAND High;
  UINT64 Usable;
  UINT64 Gaps;
  UINT64 Other;
  UINT64 Excluded;
  UINT64 First;
  UINT64 FirstSize;
  UINTN Slots;
  BOOLEAN HeadFree;
  UINT64 Best;
  UINT64 BestBytes;
} MAP_SNAPSHOT;

STATIC VOID
ObserveBand (BAND *Band, UINT64 Start, UINT64 End)
{
  if (End <= Start)
    return;
  if (Band->Bytes == 0 || Start < Band->Start)
    Band->Start = Start;
  if (End > Band->End)
    Band->End = End;
  Band->Bytes += End - Start;
}

/* Copy defined members, not compiler padding or the vendor extension. */
STATIC VOID
CopyDescriptor (EFI_MEMORY_DESCRIPTOR *To, CONST EFI_MEMORY_DESCRIPTOR *From)
{
  To->Type = From->Type;
  To->PhysicalStart = From->PhysicalStart;
  To->VirtualStart = From->VirtualStart;
  To->NumberOfPages = From->NumberOfPages;
  To->Attribute = From->Attribute;
}

/* Caller must supply a fresh zeroed result. A failed result must be ignored.
 * The sorted copy retains descriptor boundaries used by DarwinWindowStart.
 * Reject malformed maps instead of guessing at coverage or conflating a gap
 * with a descriptor for reserved, runtime, MMIO or boot services memory. */
STATIC EFI_STATUS
Summarize (CONST VOID *Buffer, UINTN Size, UINTN Stride, UINT32 Version,
           MAP_SNAPSHOT *M)
{
  STATIC EFI_MEMORY_DESCRIPTOR Rows[MAX_ROWS];
  UINT64 Pairs[SLOT_COUNT * 2];
  CONST UINT64 End = V6_BASE + WINDOW_BYTES;
  UINTN Bytes;
  if (Buffer == NULL || M == NULL || ((UINTN)Buffer & 7) ||
      Size == 0 || Size > MAP_CAPACITY || Stride < sizeof (Rows[0]) ||
      (Stride & 7) || Size % Stride || Version != EFI_MEMORY_DESCRIPTOR_VERSION)
    return EFI_COMPROMISED_DATA;
  M->Count = Size / Stride;
  if (M->Count > MAX_ROWS)
    return EFI_BAD_BUFFER_SIZE;
  Bytes = M->Count * sizeof (Rows[0]);
  for (UINTN I = 0; I < M->Count; ++I) {
    CONST EFI_MEMORY_DESCRIPTOR *D = (CONST EFI_MEMORY_DESCRIPTOR *)
      ((CONST UINT8 *)Buffer + I * Stride);
    UINT64 A = D->PhysicalStart;
    UINTN J = I;
    if ((A & (EFI_PAGE_SIZE - 1)) || D->NumberOfPages == 0 ||
        D->NumberOfPages > (MAX_UINT64 - A) / EFI_PAGE_SIZE ||
        (DarwinMemoryUsable (D->Type) && (D->Attribute & EFI_MEMORY_RUNTIME)))
      return EFI_COMPROMISED_DATA;
    while (J && Rows[J - 1].PhysicalStart > A) {
      CopyDescriptor (&Rows[J], &Rows[J - 1]);
      --J;
    }
    CopyDescriptor (&Rows[J], D);
  }
  UINT64 PreviousEnd = 0;
  for (UINTN I = 0; I < M->Count; ++I) {
    UINT64 A = Rows[I].PhysicalStart;
    UINT64 B = A + Rows[I].NumberOfPages * EFI_PAGE_SIZE;
    BOOLEAN Usable = DarwinMemoryUsable (Rows[I].Type);
    if (A < PreviousEnd)
      return EFI_COMPROMISED_DATA;
    PreviousEnd = B;
    if (Usable) {
      ObserveBand (&M->Low, A, MIN (B, FOUR_GIB));
      ObserveBand (&M->High, MAX (A, FOUR_GIB), B);
    }
    if (A < End && B > V6_BASE) {
      UINT64 N = MIN (B, End) - MAX (A, V6_BASE);
      if (Usable)
        M->Usable += N;
      else
        M->Other += N;
    }
  }
  M->Gaps = WINDOW_BYTES - M->Usable - M->Other;
  M->HeadFree = DarwinRunEnd (Rows, Bytes, sizeof (Rows[0]), TRUE, V6_BASE,
                             V6_BASE + V6_HEAD) == V6_BASE + V6_HEAD;
  M->Slots = DarwinWindowExclusions (Rows, Bytes, sizeof (Rows[0]),
                                    V6_BASE, WINDOW_BYTES, (UINT8 *)Pairs,
                                    SLOT_COUNT, &M->Excluded);
  if (M->Excluded < M->Gaps + M->Other || M->Excluded > WINDOW_BYTES ||
      DarwinWindowUsable (Rows, Bytes, sizeof (Rows[0]), V6_BASE, WINDOW_BYTES) != M->Usable)
    return EFI_COMPROMISED_DATA;
  M->First = Pairs[0];
  M->FirstSize = Pairs[1];
  M->Best = DarwinWindowStart (Rows, Bytes, sizeof (Rows[0]), BLOCK_BYTES,
                               LINK_OFFSET, V6_HEAD, WINDOW_BYTES, FLOOR_PA,
                               MAX_UINT64, 0, &M->BestBytes);
  return EFI_SUCCESS;
}

#endif
