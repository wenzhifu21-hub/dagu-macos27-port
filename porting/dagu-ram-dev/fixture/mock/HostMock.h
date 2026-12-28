#ifndef HOST_MOCK_H
#define HOST_MOCK_H
/* Host-only ABI stand-ins for the small subset used by the two C files.
 * All addresses passed to map callbacks are synthetic page indices * 4096.
 * No EFI, hardware, physical mapping, or firmware I/O is implemented here. */
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#define IN
#define OUT
#define CONST const
#define STATIC static
#define VOID void
#define EFIAPI
typedef uint8_t UINT8;
typedef uint16_t UINT16;
typedef uint32_t UINT32;
typedef uint64_t UINT64;
typedef uint16_t CHAR16;
typedef char CHAR8;
typedef size_t UINTN;
typedef intptr_t INTN;
typedef uint64_t EFI_STATUS;
typedef uint64_t EFI_PHYSICAL_ADDRESS;
typedef uint64_t EFI_VIRTUAL_ADDRESS;
typedef void *EFI_HANDLE;
typedef struct { UINT32 Data1; UINT16 Data2, Data3; UINT8 Data4[8]; } EFI_GUID;
typedef struct { unsigned unused; } EFI_SYSTEM_TABLE;
typedef enum { EfiReservedMemoryType = 0, EfiConventionalMemory = 7 } EFI_MEMORY_TYPE;
typedef struct {
  UINT32 Type;
  EFI_PHYSICAL_ADDRESS PhysicalStart;
  EFI_VIRTUAL_ADDRESS VirtualStart;
  UINT64 NumberOfPages;
  UINT64 Attribute;
} EFI_MEMORY_DESCRIPTOR;
#define EFI_SUCCESS UINT64_C(0)
#define EFI_ERR(x) (UINT64_C(0x8000000000000000) | (x))
#define EFI_BUFFER_TOO_SMALL EFI_ERR(5)
#define EFI_OUT_OF_RESOURCES EFI_ERR(9)
#define EFI_NOT_FOUND EFI_ERR(14)
#define EFI_PROTOCOL_ERROR EFI_ERR(24)
#define EFI_ERROR(s) (((s) & EFI_ERR(0)) != 0)
#define SIZE_1KB ((UINTN)1024)
#define EFI_PAGES_TO_SIZE(n) ((UINT64)(n) * UINT64_C(4096))
#define EFI_D_ERROR 1
#define EFI_D_WARN 2
#define DEBUG(x) do {} while (0)
typedef struct {
  EFI_STATUS (*GetMemoryMap)(UINTN *, EFI_MEMORY_DESCRIPTOR *, UINTN *, UINTN *, UINT32 *);
  EFI_STATUS (*LocateProtocol)(EFI_GUID *, VOID *, VOID **);
} HOST_BOOT_SERVICES;
extern HOST_BOOT_SERVICES *gBS;
VOID *AllocateZeroPool(UINTN size);
VOID FreePool(VOID *p);
typedef INTN (*HOST_COMPARE)(CONST VOID *, CONST VOID *);
VOID PerformQuickSort(VOID *base, UINTN count, UINTN size, HOST_COMPARE cmp);
#endif
