/* Host-only tests for frozen public source. These mocks never access actual
 * memory addresses, firmware, the network, or a device. The integer range
 * [0,8) consists solely of virtual test page indices. */
#include "mock/HostMock.h"
#include "mock/Protocol/EFIRamPartition.h"
#include "source/driver/RamManager.c"
#include <assert.h>

enum { NPAGE = 8, NMAX = 16 };
typedef struct { EFI_MEMORY_DESCRIPTOR d; UINT64 opaque_tail; } Slot;
typedef struct { UINT64 start, count; EFI_MEMORY_TYPE type; int failed; } Attempt;
STATIC Slot slots[NMAX];
STATIC RamPartitionEntry partitions[NMAX];
STATIC Attempt attempts[NMAX];
STATIC size_t nslots, nparts, nattempts, getmap_calls, getparts_calls, locate_calls;
STATIC int fail_map_once, fail_locate;
EFI_GUID gEfiRamPartitionProtocolGuid = EFI_RAMPARTITION_PROTOCOL_GUID;

STATIC void require(int ok, const char *msg) {
  if (!ok) { fprintf(stderr, "FAIL: %s\n", msg); exit(1); }
}

STATIC void setdesc(size_t i, unsigned lo, unsigned hi) {
  require(i < NMAX && lo < hi && hi <= NPAGE, "synthetic descriptor bounds");
  slots[i] = (Slot){ .d = {
    .Type = EfiReservedMemoryType, .PhysicalStart = EFI_PAGES_TO_SIZE(lo),
    .NumberOfPages = hi-lo, .Attribute = 0 },
    .opaque_tail = UINT64_C(0xaabbccdd11223344) + i };
}
STATIC void setpart(size_t i, unsigned lo, unsigned hi) {
  require(i < NMAX && lo < hi && hi <= NPAGE, "synthetic partition bounds");
  partitions[i] = (RamPartitionEntry){ EFI_PAGES_TO_SIZE(lo), EFI_PAGES_TO_SIZE(hi-lo) };
}
VOID *AllocateZeroPool(UINTN n) { return calloc(1, n ? n : 1); }
VOID FreePool(VOID *p) { free(p); }
VOID PerformQuickSort(VOID *base, UINTN count, UINTN size, HOST_COMPARE cmp) {
  /* Host sorting mock preserves all descriptor stride bytes. */
  UINT8 *bytes = base;
  if (count < 2) return;
  UINT8 *tmp = malloc(size);
  require(tmp != NULL, "sort allocation");
  for (UINTN i = 1; i < count; ++i) {
    memcpy(tmp, bytes + i*size, size);
    UINTN j = i;
    while (j && cmp(bytes + (j-1)*size, tmp) > 0) {
      memmove(bytes + j*size, bytes + (j-1)*size, size);
      --j;
    }
    memcpy(bytes + j*size, tmp, size);
  }
  free(tmp);
}
EFI_STATUS MapMemoryRegion(EFI_PHYSICAL_ADDRESS start, UINT64 length, EFI_MEMORY_TYPE type) {
  /* Deliberately records only; does not map or dereference any address. */
  require(nattempts < NMAX, "attempt recorder capacity");
  require(start % 4096 == 0 && length % 4096 == 0 && length > 0, "page-aligned attempt");
  require(start/4096 < NPAGE && length/4096 <= NPAGE-start/4096, "synthetic attempt bounds");
  require(type == EfiConventionalMemory, "ordinary mapping type");
  int failed = fail_map_once && nattempts == 0;
  attempts[nattempts++] = (Attempt){start/4096, length/4096, type, failed};
  return failed ? EFI_OUT_OF_RESOURCES : EFI_SUCCESS;
}
STATIC EFI_STATUS mock_get_map(UINTN *bytes, EFI_MEMORY_DESCRIPTOR *data,
                              UINTN *key, UINTN *stride, UINT32 *ver) {
  ++getmap_calls;
  UINTN needed=nslots*sizeof(Slot);
  if (!data || *bytes < needed) {
    *bytes=needed; return EFI_BUFFER_TOO_SMALL;
  }
  memcpy(data, slots, needed); *bytes=needed;
  if (stride) *stride=sizeof(Slot);
  if (key) *key=17;
  if (ver) *ver=1;
  return EFI_SUCCESS;
}
STATIC EFI_STATUS mock_get_parts(EFI_RAMPARTITION_PROTOCOL *self,
                                RamPartitionEntry *data, UINT32 *count) {
  (void)self;
  ++getparts_calls;
  if (!data || *count < nparts) {
    *count=(UINT32)nparts; return EFI_BUFFER_TOO_SMALL;
  }
  memcpy(data, partitions, nparts*sizeof(*partitions)); *count=(UINT32)nparts;
  return EFI_SUCCESS;
}
STATIC EFI_RAMPARTITION_PROTOCOL mock_protocol = {
  .Revision=EFI_RAMPARTITION_PROTOCOL_REVISION, .GetRamPartitions=mock_get_parts };
STATIC EFI_STATUS mock_locate(EFI_GUID *g, VOID *registration, VOID **out) {
  (void)registration;
  ++locate_calls;
  require(memcmp(g, &gEfiRamPartitionProtocolGuid, sizeof(*g)) == 0, "expected ordinary mock protocol");
  if (fail_locate) return EFI_NOT_FOUND;
  *out=&mock_protocol;
  return EFI_SUCCESS;
}
STATIC HOST_BOOT_SERVICES mock_bs={mock_get_map, mock_locate};
HOST_BOOT_SERVICES *gBS=&mock_bs;
EFI_STATUS GetRamPartitions(EFI_HANDLE, EFI_SYSTEM_TABLE *);

STATIC unsigned oracle(unsigned lo, unsigned hi, unsigned cover) {
  unsigned expected=0;
  for (unsigned page=0; page<NPAGE; ++page) {
    if (page>=lo && page<hi && !(cover & (1u<<page))) expected|=(1u<<page);
  }
  return expected;
}
STATIC unsigned measured(int success_only) {
  unsigned observed=0;
  for (size_t i=0; i<nattempts; ++i) {
    if (success_only && attempts[i].failed) continue;
    for (UINT64 j=attempts[i].start; j<attempts[i].start+attempts[i].count; ++j) {
      unsigned bit=1u<<j;
      require(!(observed & bit), "no repeated synthetic page");
      observed |= bit;
    }
  }
  return observed;
}
STATIC unsigned runs(unsigned mask) {
  unsigned count=0, previous=0;
  for (unsigned i=0; i<NPAGE; ++i) {
    unsigned here=(mask>>i)&1u;
    if(here && !previous) ++count;
    previous=here;
  }
  return count;
}
STATIC void verify(unsigned expected) {
  require(measured(0)==expected, "set difference by independent per-page oracle");
  require(nattempts==runs(expected),"maximal gap intervals");
}
STATIC void exhaustive(void) {
  unsigned nw=0;
  /* Direct test of the unchanged ParseMemoryRange entry: establish its test-only
   * static snapshot from a host buffer, not a platform memory map. */
  DescriptorSize=sizeof(Slot);
  EfiMemoryMap=(EFI_MEMORY_DESCRIPTOR *)slots;
  for (unsigned lo=0; lo<NPAGE;++lo) for(unsigned hi=lo+1;hi<=NPAGE;++hi)
    for(unsigned cover=0;cover<(1u<<NPAGE);++cover) {
      nslots=0; nattempts=0;
      for(unsigned p=0;p<NPAGE;++p) if(cover&(1u<<p)) setdesc(nslots++,p,p+1);
      EfiMemoryMapSize=nslots*sizeof(Slot);
      ParseMemoryRange(EFI_PAGES_TO_SIZE(lo), EFI_PAGES_TO_SIZE(hi));
      verify(oracle(lo,hi,cover)); ++nw;
    }
  require(nw==9216,"exhaustive case count");
  nslots=2; nattempts=0;
  setdesc(0,2,5); setdesc(1,4,6);
  EfiMemoryMapSize=nslots*sizeof(Slot);
  ParseMemoryRange(EFI_PAGES_TO_SIZE(1),EFI_PAGES_TO_SIZE(7));
  verify((1u<<1)|(1u<<6));
  printf("PASS: %u exhaustive synthetic cases + 1 overlapping-descriptor case; stride=%zu\n",nw,sizeof(Slot));
}
STATIC void integration(int fail_one) {
  /* One fresh process per entry-point lifecycle; deliberately unordered inputs. */
  fail_map_once=fail_one;
  nparts=2; setpart(0,5,8); setpart(1,0,3);
  nslots=3; setdesc(0,6,7); setdesc(1,1,2); setdesc(2,7,8);
  require(GetRamPartitions(NULL,NULL)==EFI_SUCCESS,"mock protocol constructor");
  require(locate_calls==1 && getparts_calls==2,"two-step RAM query");
  EFI_STATUS st=ManageRam(NULL,NULL);
  require(st==EFI_SUCCESS,"entry result on normal snapshot");
  require(getmap_calls==2,"two-step memory map query");
  unsigned expected=(1u<<0)|(1u<<2)|(1u<<5);
  verify(expected);
  if(fail_one) {
    require(attempts[0].failed,"one simulated map failure");
    require(measured(1)==((1u<<2)|(1u<<5)),"failure not counted as successful mapping");
    printf("PASS: simulated individual mapping failure observed; entry still returned success (not full-map success)\n");
  } else {
    require(measured(1)==expected,"all simulated operations succeeded");
    printf("PASS: two-step mock protocol, two-step mock map, unordered descriptors and partitions, 3 exact gaps\n");
  }
}
STATIC void protocol_failure(void) {
  fail_locate=1;
  require(GetRamPartitions(NULL,NULL)==EFI_NOT_FOUND,"missing mock protocol returned");
  require(locate_calls==1 && getparts_calls==0 && nattempts==0,"no operations after mock locate failure");
  printf("PASS: mock RAM protocol not found reported; no map operations\n");
}
int main(int argc,char **argv) {
  if(argc!=2) { fprintf(stderr,"usage: %s exhaustive|integration|mapfail|protocolfail\n",argv[0]); return 2; }
  if(!strcmp(argv[1],"exhaustive")) exhaustive();
  else if(!strcmp(argv[1],"integration")) integration(0);
  else if(!strcmp(argv[1],"mapfail")) integration(1);
  else if(!strcmp(argv[1],"protocolfail")) protocol_failure();
  else return 2;
  return 0;
}
