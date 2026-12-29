/* SPDX-License-Identifier: BSD-2-Clause-Patent
 * One host process per EFI load. Only the six MRS instructions are replaced.
 */
#include "report.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define PROBE_FIXTURE
#define CHECK(c) do { if (!(c)) { fprintf (stderr, "line %d failed %s\n", __LINE__, #c); exit (1); } } while (0)
STATIC UINTN Reads;
STATIC VOID ReadBasic (CPU_SNAPSHOT *C)
{
  CHECK (Reads++ == 0);
  C->El = 1;
  C->Midr = 0x412fd050;
  C->Mmfr0 = 0x101122;
  C->Counter = 19200000;
  C->Isar1 = 0x100001;
}
STATIC VOID ReadExtended (CPU_SNAPSHOT *C) { CHECK (Reads++ == 1); C->Isar2 = 0; }
#include "probe.c"

typedef struct {
  EFI_MEMORY_DESCRIPTOR D;
  UINT64 Extra;
} ROW;

STATIC ROW
Row (UINT32 Type, UINT64 Start, UINT64 Length)
{
  ROW R = { { Type, Start, 0, Length / EFI_PAGE_SIZE, 0 }, 0xbadUL };
  return R;
}

STATIC VOID
Features (VOID)
{
  CPU_SNAPSHOT C = {0};
  for (UINT64 I = 0; I < 16; ++I) {
    C.Mmfr0 = I << 28 | I << 20;
    CHECK (PageField (&C, FALSE) == (I < 2 ? IdYes : I == 15 ? IdNo : IdUnknown));
    CHECK (PageField (&C, TRUE) == (I == 0 ? IdNo : I <= 2 ? IdYes : IdUnknown));
    for (UINT64 J = 0; J < 16; ++J) {
      for (UINTN Mode = 0; Mode < 3; ++Mode) {
        C.Isar1 = Mode == 2 ? 0 : (I << (4 + 4 * Mode)) | (J << (24 + 4 * Mode));
        C.Isar2 = Mode == 2 ? ((I << 12) | (J << 8)) : 0;
        CHECK (AuthField (&C, FALSE) == (I == 0 ? IdNo : I <= 6 ? IdYes : IdUnknown));
        CHECK (AuthField (&C, TRUE) == (J == 0 ? IdNo : J == 1 ? IdYes : IdUnknown));
      }
    }
  }
  C.Isar1 = 0x11000110;
  C.Isar2 = 0;
  CHECK (AuthField (&C, FALSE) == IdUnknown && AuthField (&C, TRUE) == IdUnknown);
  C.Isar2 = 0x1100;
  C.Isar1 = 0x1000010;
  CHECK (AuthField (&C, FALSE) == IdUnknown && AuthField (&C, TRUE) == IdUnknown);
  puts ("PASS 768 ID combinations, reserved/conflicting fields and page sizes");
}

STATIC VOID
Layouts (VOID)
{
  ROW Rows[MAX_ROWS+1];
  CONST UINT64 Page = EFI_PAGE_SIZE;
  CONST UINT64 Piece = WINDOW_BYTES / 6;
  for (UINTN Code = 0; Code < 4096; ++Code) {
    MAP_SNAPSHOT M = {0};
    UINTN Count = 0;
    UINTN Slots = 0;
    UINTN Kind = Code;
    UINT64 Gap = 0, Other = 0, Usable = 0;
    BOOLEAN Last = FALSE;
    /* Six independently classified 1 GiB regions in reverse order. */
    for (UINTN I = 6; I > 0; --I, Kind >>= 2) {
      UINTN Key = Kind & 3;
      if (Key >= 2 && !Last)
        ++Slots;
      Last = Key >= 2;
      if (Key == 3) {
        Gap += Piece;
        continue;
      }
      UINT32 Type = Key == 0 ? EfiConventionalMemory :
                    Key == 1 ? EfiLoaderData : EfiBootServicesData;
      Rows[Count++] = Row (Type, V6_BASE + (I - 1) * Piece, Piece);
      if (Key == 2)
        Other += Piece;
      else
        Usable += Piece;
    }
    Rows[Count++] = Row (EfiReservedMemoryType, 0, Page);
    CHECK (Summarize (Rows, Count * sizeof (ROW), sizeof (ROW), 1, &M) == EFI_SUCCESS);
    CHECK (M.Gaps == Gap && M.Other == Other && M.Usable == Usable);
    CHECK (M.Excluded == Other + Gap && M.Slots == Slots);
    CHECK (M.Low.Bytes + M.High.Bytes == Usable);
    CHECK (M.HeadFree == ((Code >> 10) == 0));
    if (M.Best)
      CHECK ((M.Best % BLOCK_BYTES) == LINK_OFFSET && M.BestBytes >= V6_HEAD);
  }
  MAP_SNAPSHOT M = {0};
  Rows[0] = Row (EfiConventionalMemory, FLOOR_PA, 0x300000000ULL);
  CHECK (Summarize (Rows, sizeof (ROW), sizeof (ROW), 1, &M) == EFI_SUCCESS);
  CHECK (M.Best == V6_BASE && M.BestBytes == WINDOW_BYTES && M.HeadFree);
  CHECK (M.Low.Bytes == FOUR_GIB - FLOOR_PA && M.High.Start == FOUR_GIB);
  for (UINTN I = 0; I < MAX_ROWS; ++I)
    Rows[I] = Row (EfiConventionalMemory, V6_BASE + 2 * Page * I, Page);
  M = (MAP_SNAPSHOT){0};
  CHECK (Summarize (Rows, MAX_ROWS * sizeof (ROW), sizeof (ROW), 1, &M) == EFI_SUCCESS);
  CHECK (M.Slots == SLOT_COUNT && M.Excluded == WINDOW_BYTES - SLOT_COUNT * Page);
  CHECK (M.Usable == Page * MAX_ROWS && !M.HeadFree && !M.Best);
  puts ("PASS 4096 unordered maps, 12 GiB, 512 rows, 64 exclusion slots");
  CHECK (Summarize (Rows, sizeof Rows, sizeof (ROW), 1, &M) == EFI_BAD_BUFFER_SIZE);
  CHECK (Summarize (Rows, 0, sizeof (ROW), 1, &M) == EFI_COMPROMISED_DATA);
  CHECK (Summarize (Rows, 48, 0, 1, &M) == EFI_COMPROMISED_DATA);
  CHECK (Summarize (Rows, 48, 24, 1, &M) == EFI_COMPROMISED_DATA);
  CHECK (Summarize (Rows, 47, 47, 1, &M) == EFI_COMPROMISED_DATA);
  CHECK (Summarize (Rows, 46, 48, 1, &M) == EFI_COMPROMISED_DATA);
  CHECK (Summarize (Rows, 48, 48, 2, &M) == EFI_COMPROMISED_DATA);
  CHECK (Summarize ((UINT8 *)Rows + 1, 48, 48, 1, &M) == EFI_COMPROMISED_DATA);
  CHECK (Summarize (Rows, MAP_CAPACITY + 16, 48, 1, &M) == EFI_COMPROMISED_DATA);
  Rows[0] = Rows[1];
  CHECK (Summarize (Rows, 96, 48, 1, &M) == EFI_COMPROMISED_DATA);
  Rows[0].D.Attribute |= EFI_MEMORY_RUNTIME;
  CHECK (Summarize (Rows, 48, 48, 1, &M) == EFI_COMPROMISED_DATA);
  Rows[0] = Row (EfiLoaderCode, 5, Page);
  CHECK (Summarize (Rows, 48, 48, 1, &M) == EFI_COMPROMISED_DATA);
  Rows[0] = Row (EfiLoaderCode, 0, 0);
  CHECK (Summarize (Rows, 48, 48, 1, &M) == EFI_COMPROMISED_DATA);
  Rows[0] = Row (EfiLoaderCode, MAX_UINT64 - Page + 1, Page);
  CHECK (Summarize (Rows, 48, 48, 1, &M) == EFI_COMPROMISED_DATA);
  puts ("PASS 14 invalid memory maps");
}

STATIC EFI_SYSTEM_TABLE St;
STATIC EFI_BOOT_SERVICES Bs;
STATIC EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL Out;
STATIC EFI_SIMPLE_TEXT_OUTPUT_MODE Mode;
STATIC EFI_GRAPHICS_OUTPUT_PROTOCOL Gop;
STATIC EFI_GRAPHICS_OUTPUT_PROTOCOL_MODE GopMode;
STATIC EFI_GRAPHICS_OUTPUT_MODE_INFORMATION Info;
STATIC UINTN Sets, Waits, Closes, Maps, Frames, Lines, Clears, Blits, MaxScale;
STATIC CONST CHAR8 *Scenario;
#define IS(s) (strcmp (Scenario, s) == 0)

STATIC EFI_STATUS EFIAPI
Create (UINT32 Type, EFI_TPL Tpl, EFI_EVENT_NOTIFY Callback, VOID *Context, EFI_EVENT *E)
{
  CHECK (Type == EVT_TIMER && Tpl == TPL_CALLBACK && !Callback && !Context);
  if (IS ("create"))
    return EFI_DEVICE_ERROR;
  *E = &St;
  return EFI_SUCCESS;
}

STATIC EFI_STATUS EFIAPI
Set (EFI_EVENT E, EFI_TIMER_DELAY Type, UINT64 Ticks)
{
  CHECK (E == &St && Type == TimerRelative && Sets < 2);
  CHECK (Ticks == (Sets == 0 ? 2ULL : 45ULL) * 10000000);
  ++Sets;
  return IS ("set") ? EFI_DEVICE_ERROR : EFI_SUCCESS;
}

STATIC EFI_STATUS EFIAPI
Wait (UINTN Count, EFI_EVENT *E, UINTN *Index)
{
  CHECK (Count == 1 && *E == &St && Waits++ < Sets);
  *Index = IS ("index") ? 1 : 0;
  return IS ("wait") ? EFI_DEVICE_ERROR : EFI_SUCCESS;
}

STATIC EFI_STATUS EFIAPI Close (EFI_EVENT E)
{
  CHECK (E == &St && Closes++ == 0);
  return IS ("close") ? EFI_DEVICE_ERROR : EFI_SUCCESS;
}

STATIC EFI_STATUS EFIAPI
GetMap (UINTN *Size, EFI_MEMORY_DESCRIPTOR *D, UINTN *Key, UINTN *Stride, UINT32 *Version)
{
  CHECK (*Size == MAP_CAPACITY && Waits == 1 && Reads == 2 && Maps++ == 0);
  *Key = 1;
  *Stride = sizeof (*D);
  *Size = *Stride;
  *Version = IS ("version") ? 2 : 1;
  *D = Row (EfiConventionalMemory, FLOOR_PA, 0x300000000ULL).D;
  if (IS ("larger"))
    return EFI_BUFFER_TOO_SMALL;
  return IS ("warning") ? EFI_WARN_STALE_DATA : EFI_SUCCESS;
}

STATIC EFI_STATUS EFIAPI Query (EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL *P, UINTN N, UINTN *W, UINTN *H)
{
  CHECK (P == &Out && N == 0);
  *W = IS ("narrow") ? COLS : 80;
  *H = IS ("short") ? LINES : 25;
  return EFI_SUCCESS;
}

STATIC EFI_STATUS EFIAPI Clear (EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL *P)
{
  CHECK (P == &Out);
  ++Clears;
  return IS ("clear") ? EFI_DEVICE_ERROR : EFI_SUCCESS;
}

STATIC EFI_STATUS EFIAPI Print (EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL *P, CHAR16 *Line16)
{
  CHECK (P == &Out);
  ++Lines;
  UINTN I = 0;
  while (Line16[I] != '\r') {
    CHECK (I < COLS && Line16[I] >= 32 && Line16[I] < 127);
    if (IS ("normal")) putchar (Line16[I]);
    ++I;
  }
  CHECK (Line16[I+1] == '\n' && Line16[I+2] == 0);
  if (IS ("normal")) putchar ('\n');
  return IS ("print") ? EFI_WARN_UNKNOWN_GLYPH : EFI_SUCCESS;
}

STATIC EFI_STATUS EFIAPI
Blt (EFI_GRAPHICS_OUTPUT_PROTOCOL *G, PIXEL *P, EFI_GRAPHICS_OUTPUT_BLT_OPERATION Op,
     UINTN Sx, UINTN Sy, UINTN X, UINTN Y, UINTN W, UINTN H, UINTN Delta)
{
  CHECK (G == &Gop && P && !Sx && !Sy && !Delta && W && H);
  CHECK (X + W <= Info.HorizontalResolution && Y + H <= Info.VerticalResolution);
  if (Op == EfiBltVideoFill) {
    CHECK (!X && !Y && W == Info.HorizontalResolution && H == Info.VerticalResolution);
    ++Frames;
    return EFI_SUCCESS;
  }
  CHECK (Op == EfiBltBufferToVideo && P == Pixels && W * H <= ARRAY_SIZE (Pixels));
  CHECK (H % GLYPH_H == 0 && H / GLYPH_H <= MAX_SCALE);
  MaxScale = MAX (MaxScale, H / GLYPH_H);
  UINTN Ink = 0;
  for (UINTN I = 0; I < W * H; ++I)
    if (P[I].Red != 10) ++Ink;
  CHECK (Ink > 0 && Ink < W * H);
  ++Blits;
  return IS ("blit") ? EFI_DEVICE_ERROR : EFI_SUCCESS;
}

STATIC EFI_STATUS EFIAPI
Locate (EFI_GUID *Guid, VOID *Search, VOID **OutGop)
{
  CHECK (Guid == &GopGuid && !Search);
  *OutGop = &Gop;
  return IS ("text") ? EFI_NOT_FOUND : EFI_SUCCESS;
}

int main (int argc, char **argv)
{
  CHECK (argc == 2);
  Scenario = argv[1];
  if (IS ("layout")) {
    Layouts ();
    Features ();
    REPORT R = {0};
    for (UINTN I = 0; I < COLS+1; ++I)
      Put (&R, 'X');
    CHECK (R.Failed && Display (&St, NULL, &R) == EFI_BAD_BUFFER_SIZE);
    return 0;
  }
  St.BootServices = &Bs;
  St.ConOut = (IS ("onlygop") || IS ("none")) ? NULL : &Out;
  Out.Mode = &Mode;
  Out.QueryMode = Query;
  Out.ClearScreen = Clear;
  Out.OutputString = Print;
  Bs.CreateEvent = Create;
  Bs.SetTimer = Set;
  Bs.WaitForEvent = Wait;
  Bs.CloseEvent = Close;
  Bs.GetMemoryMap = GetMap;
  Bs.LocateProtocol = IS ("none") ? NULL : Locate;
  Gop.Mode = &GopMode;
  GopMode.Info = &Info;
  GopMode.SizeOfInfo = sizeof (Info);
  Gop.Blt = Blt;
  Info.HorizontalResolution = IS ("small") ? 320 : IS ("landscape") ? 2560 : 1600;
  Info.VerticalResolution = IS ("small") ? 200 : IS ("landscape") ? 1600 : 2560;
  EFI_STATUS S = efi_main (NULL, &St);
  CHECK (Closes == (IS ("create") ? 0U : 1U));
  if (IS ("create") || IS ("wait") || IS ("set") || IS ("index") || IS ("none")) {
    CHECK (S == (IS ("none") ? EFI_UNSUPPORTED : EFI_DEVICE_ERROR));
    CHECK (!Maps && Reads < 2);
    return 0;
  }
  CHECK (Sets == 2 && Waits == 2 && Reads == 2 && Maps == 1);
  if (IS ("larger") || IS ("version") || IS ("warning")) {
    CHECK (S == (IS ("larger") ? EFI_BUFFER_TOO_SMALL :
                 IS ("version") ? EFI_COMPROMISED_DATA : EFI_DEVICE_ERROR));
    CHECK (Lines == 20 && Blits == 20);
    return 0;
  }
  CHECK (S == (IS ("close") ? EFI_DEVICE_ERROR : EFI_SUCCESS));
  if (IS ("text"))
    CHECK (!Blits && Lines == 28);
  else if (IS ("small"))
    /* The first 8 rows fit. The final 20 require text fallback. */
    CHECK (Frames == 1 && Blits == 8 && Lines == 48);
  else if (IS ("blit"))
    CHECK (Frames == 2 && Blits == 2 && Lines == 56 && Clears == 4);
  else {
    CHECK (Frames == 2 && Blits == 28);
    CHECK (MaxScale == (IS ("landscape") ? 5U : MAX_SCALE));
    if (IS ("normal")) CHECK (Lines == 28 && Clears == 2);
    if (IS ("narrow") || IS ("onlygop")) CHECK (!Lines);
  }
  return 0;
}
