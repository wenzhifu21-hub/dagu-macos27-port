// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host-only adaptation of the dagu RAM fixture at a553624. Link the actual
// two C units against public Mu headers. No physical addresses are read.
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <Library/DebugLib.h>
#include <Library/MemoryAllocationLib.h>
#include <Library/MemoryAllocationHelperLib.h>
#include <Library/RamManagerLib.h>
#include <Library/SortLib.h>
#include <Library/UefiBootServicesTableLib.h>
#include <Protocol/EFIRamPartition.h>

EFI_STATUS EFIAPI ManageRam (EFI_HANDLE, EFI_SYSTEM_TABLE *);
#ifdef BASELINE
EFI_STATUS EFIAPI GetRamPartitions (EFI_HANDLE, EFI_SYSTEM_TABLE *);
#endif

typedef struct { EFI_MEMORY_DESCRIPTOR Desc; UINT64 Tail; } SLOT;
typedef enum {
  Normal, NoProtocol, NullProtocol, NoMethod, PartitionProbe, PartitionFetch,
  EmptyCount, ExcessCount, GrowCount, LostCount, Pool1, Pool2, Pool3,
  MapProbe, BadProbe, EmptyProbe, HugeProbe, MapFetch, MapGrew, BadSize, TooLarge,
  NoStride, TinyStride, OddStride, NewVersion, BadPages, PageWrap, MisalignedPage,
  Overlap, RangeWrap, MisalignedRange, UnsortedMap, UnsortedRanges, ManySlots
} CASE;

#define CHECK(c) do { if (!(c)) { fprintf(stderr, "case %d, line %d: %s\n", \
  (int)F.Test, __LINE__, #c); exit(1); } } while (0)

// Synthetic indices, deliberately above 4 GiB to expose narrowing.
#define PAGE(n) (0x400000000ULL + (UINT64)(n) * EFI_PAGE_SIZE)
STATIC struct {
  CASE Test;
  SLOT Slots[10];
  RamPartitionEntry Parts[255];
  VOID *Pools[3];
  UINTN SlotCount, PartCount;
  UINTN PoolCalls, Live, Locates, Gets, Maps, Attempts, FailAt;
  unsigned Tried, Mapped;
  UINTN Reports;
  EFI_STATUS ReportStatus;
} F;

#ifndef MDEPKG_NDEBUG
BOOLEAN EFIAPI DebugPrintEnabled (VOID) { return TRUE; }
BOOLEAN EFIAPI DebugPrintLevelEnabled (UINTN level) { return (level & 0x80000042U) != 0; }
VOID EFIAPI DebugPrint (UINTN level, CONST CHAR8 *format, ...) {
  if (strncmp(format, "dagu RAM ", 9) != 0) return;
  ++F.Reports;
  va_list args;
  va_start(args, format);
  if (level == EFI_D_ERROR) {
    CHECK(strcmp(format, "dagu RAM %a failed (%r)\n") == 0);
    CONST CHAR8 *phase = F.FailAt ? "mapping" : F.Test < Pool3 ? "protocol" :
                         F.Test < BadPages ? "snapshot" : "validation";
    CHECK(strcmp(va_arg(args, CONST CHAR8 *), phase) == 0);
    F.ReportStatus = va_arg(args, EFI_STATUS);
    CHECK(EFI_ERROR(F.ReportStatus));
  } else {
    CHECK(level == EFI_D_INFO);
    CHECK(strcmp(format, "dagu RAM %u partitions, %Lu initial EFI descriptors\n") == 0);
    CHECK(va_arg(args, UINT32) == F.PartCount);
    CHECK(va_arg(args, UINT64) == F.SlotCount);
  }
  va_end(args);
}
#endif

STATIC VOID Descriptor (UINTN i, UINTN lo, UINTN hi) {
  F.Slots[i].Desc.Type = EfiReservedMemoryType;
  F.Slots[i].Desc.PhysicalStart = PAGE(lo);
  F.Slots[i].Desc.NumberOfPages = hi - lo;
  F.Slots[i].Tail = 0x1122334499887766ULL + i;
}

STATIC VOID Partition (UINTN i, UINTN lo, UINTN hi) {
  F.Parts[i].Base = PAGE(lo);
  F.Parts[i].AvailableLength = PAGE(hi) - PAGE(lo);
}

STATIC VOID Reset (CASE test) {
  CHECK(F.Live == 0);
  memset(&F, 0, sizeof F);
  F.Test = test;
  F.PartCount = 2;
  Partition(0, 5, 8);
  Partition(1, 0, 3);
  F.SlotCount = 3;
  Descriptor(0, 6, 7);
  Descriptor(1, 1, 2);
  Descriptor(2, 7, 8);
}

VOID *EFIAPI AllocateZeroPool (UINTN size) {
  CHECK(size != 0 && size <= 4 * SIZE_1MB && F.PoolCalls < 3);
  UINTN i = F.PoolCalls++;
  if (F.Test == (CASE)(Pool1 + i)) return NULL;
  F.Pools[i] = calloc(1, (size_t)size);
  CHECK(F.Pools[i] != NULL);
  ++F.Live;
  return F.Pools[i];
}

VOID EFIAPI FreePool (VOID *p) {
  CHECK(p != NULL);
  for (UINTN i = 0; i < F.PoolCalls; ++i) {
    if (p == F.Pools[i]) {
      F.Pools[i] = NULL;
      --F.Live;
      free(p);
      return;
    }
  }
  CHECK(0 && "unowned pool");
}

STATIC SORT_COMPARE Compare;
STATIC int CompareSlots (const void *a, const void *b) {
  INTN c = Compare(a, b);
  return (c > 0) - (c < 0);
}

VOID EFIAPI PerformQuickSort (VOID *base, UINTN count, UINTN stride, SORT_COMPARE compare) {
  if ((F.Test == UnsortedMap && stride == sizeof(SLOT)) ||
      (F.Test == UnsortedRanges && stride == sizeof(EFI_MEMORY_RANGE))) return;
  Compare = compare;
  qsort(base, (size_t)count, (size_t)stride, CompareSlots);
}

EFI_STATUS MapMemoryRegion (EFI_PHYSICAL_ADDRESS base, UINT64 length, EFI_MEMORY_TYPE type) {
  CHECK(type == EfiConventionalMemory && base >= PAGE(0) && base < PAGE(8));
  CHECK(length > 0 && length <= PAGE(8) - base && ((base | length) & EFI_PAGE_MASK) == 0);
  ++F.Attempts;
  for (UINT64 p = base; p < base + length; p += EFI_PAGE_SIZE) {
    unsigned bit = 1u << ((p - PAGE(0)) / EFI_PAGE_SIZE);
    CHECK(!(F.Tried & bit));
    F.Tried |= bit;
    if (F.Attempts != F.FailAt) F.Mapped |= bit;
  }
  return F.Attempts == F.FailAt ? EFI_DEVICE_ERROR : EFI_SUCCESS;
}

STATIC EFI_STATUS EFIAPI GetParts (EFI_RAMPARTITION_PROTOCOL *self, RamPartitionEntry *data,
                                   UINT32 *count) {
  ++F.Gets;
  CHECK(self != NULL && count != NULL);
  if (data == NULL) {
    CHECK(F.Gets == 1 && *count == 0);
    if (F.Test == PartitionProbe) return EFI_UNSUPPORTED;
    *count = F.Test == EmptyCount ? 0 : F.Test == ExcessCount ? 256 : (UINT32)F.PartCount;
    return EFI_BUFFER_TOO_SMALL;
  }
  CHECK(F.Gets == 2 && *count == F.PartCount);
  if (F.Test == PartitionFetch) return EFI_DEVICE_ERROR;
  memcpy(data, F.Parts, (size_t)F.PartCount * sizeof(*data));
  if (F.Test == GrowCount) ++*count;
  if (F.Test == LostCount) *count = 0;
  return EFI_SUCCESS;
}

EFI_GUID gEfiRamPartitionProtocolGuid = EFI_RAMPARTITION_PROTOCOL_GUID;
STATIC EFI_RAMPARTITION_PROTOCOL Protocol = { .Revision = EFI_RAMPARTITION_PROTOCOL_REVISION };

STATIC EFI_STATUS EFIAPI Locate (EFI_GUID *guid, VOID *registration, VOID **out) {
  CHECK(++F.Locates == 1 && registration == NULL && guid == &gEfiRamPartitionProtocolGuid);
  if (F.Test == NoProtocol) return EFI_NOT_FOUND;
  Protocol.GetRamPartitions = F.Test == NoMethod ? NULL : GetParts;
  *out = F.Test == NullProtocol ? NULL : &Protocol;
  return EFI_SUCCESS;
}

STATIC EFI_STATUS EFIAPI GetMap (UINTN *bytes, EFI_MEMORY_DESCRIPTOR *data, UINTN *key,
                                 UINTN *stride, UINT32 *version) {
  UINTN need = F.SlotCount * sizeof(SLOT);
  ++F.Maps;
#ifndef BASELINE
  CHECK(key && stride && version);
#endif
  if (data == NULL) {
    CHECK(F.Maps == 1 && *bytes == 0);
    if (F.Test == MapProbe) return EFI_NOT_READY;
    *bytes = F.Test == HugeProbe ? MAX_UINTN : F.Test == EmptyProbe ? 0 : need;
    return F.Test == BadProbe ? EFI_SUCCESS : EFI_BUFFER_TOO_SMALL;
  }
  CHECK(F.Maps == 2 && *bytes >= need);
  if (F.Test == MapFetch) return EFI_DEVICE_ERROR;
  if (F.Test == MapGrew) { ++*bytes; return EFI_BUFFER_TOO_SMALL; }
  if (F.Test == ManySlots) {
    SLOT *rows = (SLOT *)data;
    for (UINTN i = 0; i < F.SlotCount; ++i) rows[i] = F.Slots[1];
  } else {
    memcpy(data, F.Slots, (size_t)need);
  }
  *bytes = F.Test == TooLarge ? *bytes + sizeof(SLOT) : F.Test == BadSize ? need - 1 : need;
  if (key) *key = 17;
  if (stride) *stride = F.Test == NoStride ? 0 : F.Test == TinyStride ? 8 :
                        F.Test == OddStride ? 41 : sizeof(SLOT);
  if (version) *version = F.Test == NewVersion ? 2 : EFI_MEMORY_DESCRIPTOR_VERSION;
  return EFI_SUCCESS;
}

STATIC EFI_BOOT_SERVICES Boot = { .GetMemoryMap = GetMap, .LocateProtocol = Locate };
EFI_BOOT_SERVICES *gBS = &Boot;

#ifndef BASELINE
STATIC VOID Run (EFI_STATUS expected, UINTN attempts) {
  CHECK(ManageRam(NULL, NULL) == expected);
  CHECK(F.Live == 0 && F.Attempts == attempts);
#ifndef MDEPKG_NDEBUG
  CHECK(F.Reports == 1 && F.ReportStatus == expected);
#endif
}

STATIC VOID Coverage (VOID) {
  unsigned cases = 0;
  for (unsigned lo = 0; lo < 8; ++lo) for (unsigned hi = lo + 1; hi <= 8; ++hi) {
    for (unsigned cover = 0; cover < 256; ++cover) {
      Reset(Normal);
      F.PartCount = 1;
      Partition(0, lo, hi);
      F.SlotCount = 0;
      unsigned mask = 0, runs = 0;
      for (unsigned p = 0; p < 8; ++p) {
        if (cover & (1u << p)) {
          Descriptor(F.SlotCount++, p, p + 1);
        } else if (lo <= p && p < hi) {
          if (p == 0 || !(mask & (1u << (p - 1)))) ++runs;
          mask |= 1u << p;
        }
      }
      // Even the all-free test has a real descriptor outside the interval.
      Descriptor(F.SlotCount++, 9, 10);
      Run(EFI_SUCCESS, runs);
      CHECK(F.Tried == mask && F.Mapped == mask);
      ++cases;
    }
  }
  CHECK(cases == 9216);
  Reset(Normal);
  F.PartCount = 1; Partition(0, 1, 7);
  F.SlotCount = 2; Descriptor(0, 4, 6); Descriptor(1, 2, 5);
  Run(EFI_SUCCESS, 2);
  CHECK(F.Mapped == ((1u << 1) | (1u << 6)));
  Reset(Normal);
  F.PartCount = 255;
  for (UINTN i = 0; i < F.PartCount; ++i) Partition(i, i, i + 1);
  F.SlotCount = 1; Descriptor(0, 0, 255);
  Run(EFI_SUCCESS, 0);
  Reset(ManySlots);
  F.PartCount = 1; Partition(0, 0, 3); F.SlotCount = 65537;
  Run(EFI_SUCCESS, 2);
  CHECK(F.Mapped == 5);
  puts("PASS 9216 page masks, overlapping EFI descriptors, 255 partitions, 65537 descriptors");
}

STATIC VOID Failures (VOID) {
  STATIC CONST struct { CASE Test; EFI_STATUS Status; } cases[] = {
    { NoProtocol, EFI_NOT_FOUND }, { NullProtocol, EFI_PROTOCOL_ERROR }, { NoMethod, EFI_PROTOCOL_ERROR },
    { PartitionProbe, EFI_UNSUPPORTED }, { PartitionFetch, EFI_DEVICE_ERROR },
    { EmptyCount, EFI_PROTOCOL_ERROR }, { ExcessCount, EFI_PROTOCOL_ERROR },
    { GrowCount, EFI_PROTOCOL_ERROR }, { LostCount, EFI_PROTOCOL_ERROR },
    { Pool1, EFI_OUT_OF_RESOURCES }, { Pool2, EFI_OUT_OF_RESOURCES }, { Pool3, EFI_OUT_OF_RESOURCES },
    { MapProbe, EFI_NOT_READY }, { BadProbe, EFI_PROTOCOL_ERROR },
    { EmptyProbe, EFI_PROTOCOL_ERROR }, { HugeProbe, EFI_PROTOCOL_ERROR },
    { MapFetch, EFI_DEVICE_ERROR }, { MapGrew, EFI_BUFFER_TOO_SMALL },
    { BadSize, EFI_PROTOCOL_ERROR }, { TooLarge, EFI_PROTOCOL_ERROR },
    { NoStride, EFI_PROTOCOL_ERROR }, { TinyStride, EFI_PROTOCOL_ERROR },
    { OddStride, EFI_PROTOCOL_ERROR }, { NewVersion, EFI_PROTOCOL_ERROR },
    { BadPages, EFI_PROTOCOL_ERROR }, { PageWrap, EFI_PROTOCOL_ERROR },
    { MisalignedPage, EFI_PROTOCOL_ERROR }, { Overlap, EFI_PROTOCOL_ERROR },
    { RangeWrap, EFI_PROTOCOL_ERROR }, { MisalignedRange, EFI_PROTOCOL_ERROR },
    { UnsortedMap, EFI_PROTOCOL_ERROR }, { UnsortedRanges, EFI_PROTOCOL_ERROR },
  };
  for (UINTN i = 0; i < ARRAY_SIZE(cases); ++i) {
    Reset(cases[i].Test);
    switch (F.Test) {
      case BadPages: F.Slots[0].Desc.NumberOfPages = 0; break;
      case PageWrap: F.Slots[0].Desc.NumberOfPages = MAX_UINT64; break;
      case MisalignedPage: ++F.Slots[0].Desc.PhysicalStart; break;
      case Overlap: Partition(0, 2, 8); break;
      case RangeWrap: F.Parts[0].Base = MAX_UINT64 - EFI_PAGE_MASK; break;
      case MisalignedRange: ++F.Parts[0].AvailableLength; break;
      default: break;
    }
    Run(cases[i].Status, 0);
    if (F.Test < Pool3) CHECK(F.Maps == 0);
  }
  STATIC CONST unsigned prefix[] = {0, 1, 5, 37};
  for (UINTN i = 1; i <= 3; ++i) {
    Reset(Normal);
    F.FailAt = i;
    Run(EFI_DEVICE_ERROR, i);
    CHECK(F.Tried == prefix[i] && F.Mapped == prefix[i - 1]);
  }
  printf("PASS %u rejected inputs and service faults, 3 fail-fast mapping positions, no leaked pools\n",
         (unsigned)ARRAY_SIZE(cases));
}
#endif

int main (void) {
  Reset(Normal);
#ifdef BASELINE
  F.FailAt = 1;
  CHECK(GetRamPartitions(NULL, NULL) == EFI_SUCCESS);
  CHECK(ManageRam(NULL, NULL) == EFI_SUCCESS);
  CHECK(F.Live == 0 && F.Attempts == 3 && F.Tried == 37 && F.Mapped == 36);
  puts("CONTROL original driver discarded first mapping error and returned EFI_SUCCESS");
#else
  Run(EFI_SUCCESS, 3);
  CHECK(F.Locates == 1 && F.Gets == 2 && F.Maps == 2 && F.Mapped == 37);
  Coverage();
  Failures();
#ifndef MDEPKG_NDEBUG
  puts("PASS one RAM diagnostic per entry, exact phase/status or counts");
#endif
#endif
  return 0;
}
