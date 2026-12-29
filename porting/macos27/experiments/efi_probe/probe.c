/* SPDX-License-Identifier: BSD-2-Clause-Patent
 * AArch64 UEFI application. Only the boot CPU is observed. No disk, runtime
 * variable, image loading, controller, system register write or reset API.
 */
#include "report.h"
#include <Protocol/GraphicsOutput.h>
#include "probe_font.h"

#define MAX_SCALE 5U
#define GLYPH_W 8U
#define GLYPH_H 19U
typedef EFI_GRAPHICS_OUTPUT_BLT_PIXEL PIXEL;
STATIC PIXEL Pixels[COLS * GLYPH_W * GLYPH_H * MAX_SCALE * MAX_SCALE];
STATIC UINT64 Buffer[MAP_CAPACITY / sizeof (UINT64)];
STATIC EFI_GUID GopGuid = EFI_GRAPHICS_OUTPUT_PROTOCOL_GUID;

#ifndef PROBE_FIXTURE
#define READ_ID(V, REG) __asm__ volatile ("mrs %0, " #REG : "=r" (V))
STATIC VOID
ReadBasic (CPU_SNAPSHOT *C)
{
  READ_ID (C->El, CurrentEL);
  C->El = (C->El >> 2) & 3;
  READ_ID (C->Midr, MIDR_EL1);
  READ_ID (C->Mmfr0, ID_AA64MMFR0_EL1);
  READ_ID (C->Counter, CNTFRQ_EL0);
  READ_ID (C->Isar1, ID_AA64ISAR1_EL1);
}

STATIC VOID
ReadExtended (CPU_SNAPSHOT *C)
{
  /* ID_AA64ISAR2_EL1 in the architectural ID space. Older cores report
   * zero for unimplemented fields. A platform may still trap ID reads. */
  READ_ID (C->Isar2, S3_0_C0_C6_2);
}
#endif

STATIC EFI_STATUS
Console (EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL *Out, CONST REPORT *R)
{
  UINTN Columns = 0;
  UINTN Rows = 0;
  if (!Out || !Out->Mode || !Out->QueryMode || !Out->ClearScreen ||
      !Out->OutputString || Out->Mode->Mode < 0 ||
      Out->QueryMode (Out, (UINTN)Out->Mode->Mode, &Columns, &Rows) != EFI_SUCCESS ||
      Columns <= COLS || Rows <= R->Count)
    return EFI_UNSUPPORTED;
  if (Out->ClearScreen (Out) != EFI_SUCCESS)
    return EFI_DEVICE_ERROR;
  for (UINTN I = 0; I < R->Count; ++I) {
    CHAR16 Text[COLS + 3];
    UINTN J = 0;
    for (; R->Text[I][J] != 0; ++J)
      Text[J] = R->Text[I][J];
    Text[J++] = '\r';
    Text[J++] = '\n';
    Text[J] = 0;
    if (Out->OutputString (Out, Text) != EFI_SUCCESS)
      return EFI_DEVICE_ERROR;
  }
  return EFI_SUCCESS;
}

STATIC EFI_STATUS
Panel (EFI_GRAPHICS_OUTPUT_PROTOCOL *Gop, CONST REPORT *R)
{
  PIXEL Background = { 30, 19, 10, 0 };
  CONST PIXEL White = { 249, 245, 231, 0 };
  CONST PIXEL Aqua = { 218, 235, 93, 0 };
  CONST PIXEL Gold = { 82, 205, 255, 0 };
  if (!Gop || !Gop->Blt || !Gop->Mode || !Gop->Mode->Info ||
      Gop->Mode->SizeOfInfo < sizeof (*Gop->Mode->Info))
    return EFI_UNSUPPORTED;
  UINTN W = Gop->Mode->Info->HorizontalResolution;
  UINTN H = Gop->Mode->Info->VerticalResolution;
  if (W > 16384 || H > 16384)
    return EFI_UNSUPPORTED;
  UINTN Length = 0;
  for (UINTN I = 0; I < R->Count; ++I) {
    UINTN J = 0;
    while (R->Text[I][J])
      ++J;
    Length = MAX (Length, J);
  }
  UINTN Scale = MIN (MAX_SCALE, MIN (W / ((Length + 2) * GLYPH_W),
                                     H / ((R->Count + 1) * GLYPH_H)));
  if (!Scale || !Length)
    return EFI_UNSUPPORTED;
  UINTN Bw = Length * GLYPH_W * Scale;
  UINTN Bh = GLYPH_H * Scale;
  UINTN X = (W - Bw) / 2;
  UINTN Y = (H - R->Count * Bh) / 2;
  if (Gop->Blt (Gop, &Background, EfiBltVideoFill, 0, 0, 0, 0, W, H, 0) != EFI_SUCCESS)
    return EFI_DEVICE_ERROR;
  for (UINTN I = 0; I < R->Count; ++I) {
    PIXEL Ink = I == 5 ? Gold : (I == 0 || I == 8 || I + 1 == R->Count ? Aqua : White);
    for (UINTN J = 0; J < Bw * Bh; ++J)
      Pixels[J] = Background;
    for (UINTN J = 0; R->Text[I][J]; ++J) {
      CONST UINT8 *Glyph = gCaFontGlyphs[(UINTN)R->Text[I][J] - 32];
      for (UINTN V = 0; V < GLYPH_H; ++V) {
        for (UINTN U = 0; U < GLYPH_W; ++U) {
          if (!(Glyph[V] & (0x80U >> U)))
            continue;
          UINTN Base = V * Scale * Bw + (J * GLYPH_W + U) * Scale;
          for (UINTN Dy = 0; Dy < Scale; ++Dy)
            for (UINTN Dx = 0; Dx < Scale; ++Dx)
              Pixels[Base + Dy * Bw + Dx] = Ink;
        }
      }
    }
    if (Gop->Blt (Gop, Pixels, EfiBltBufferToVideo, 0, 0, X, Y + I * Bh,
                  Bw, Bh, 0) != EFI_SUCCESS)
      return EFI_DEVICE_ERROR;
  }
  return EFI_SUCCESS;
}

STATIC EFI_STATUS
Display (EFI_SYSTEM_TABLE *St, EFI_GRAPHICS_OUTPUT_PROTOCOL *Gop, CONST REPORT *R)
{
  if (R->Failed || !R->Count || R->Count > LINES || R->Column)
    return EFI_BAD_BUFFER_SIZE;
  /* Console first so a VM serial console receives the exact same report.
   * A failed GOP call may have cleared the panel. Restore the text then. */
  EFI_STATUS TextStatus = Console (St->ConOut, R);
  if (!Gop)
    return TextStatus;
  if (Panel (Gop, R) == EFI_SUCCESS)
    return EFI_SUCCESS;
  return TextStatus == EFI_SUCCESS ? Console (St->ConOut, R) : EFI_DEVICE_ERROR;
}

STATIC EFI_STATUS
PauseForPhoto (EFI_BOOT_SERVICES *Bs, EFI_EVENT Event, UINTN Seconds)
{
  UINTN Index = MAX_UINTN;
  if (Bs->SetTimer (Event, TimerRelative, Seconds * 10000000ULL) != EFI_SUCCESS ||
      Bs->WaitForEvent (1, &Event, &Index) != EFI_SUCCESS || Index != 0)
    return EFI_DEVICE_ERROR;
  return EFI_SUCCESS;
}

EFI_STATUS EFIAPI
efi_main (EFI_HANDLE Image, EFI_SYSTEM_TABLE *St)
{
  STATIC REPORT Early;
  STATIC REPORT Report;
  STATIC CPU_SNAPSHOT Cpu;
  STATIC MAP_SNAPSHOT Map;
  EFI_GRAPHICS_OUTPUT_PROTOCOL *Gop = NULL;
  EFI_EVENT Event = NULL;
  EFI_STATUS Status;
  EFI_STATUS Observed = EFI_NOT_READY;
  UINTN Size = sizeof (Buffer);
  UINTN Key = 0;
  UINTN Stride = 0;
  UINT32 Version = 0;
  (VOID)Image;
  if (!St || !St->BootServices)
    return EFI_UNSUPPORTED;
  EFI_BOOT_SERVICES *Bs = St->BootServices;
  if (!Bs->CreateEvent || !Bs->SetTimer || !Bs->WaitForEvent ||
      !Bs->CloseEvent || !Bs->GetMemoryMap)
    return EFI_UNSUPPORTED;
  if (St->ConsoleOutHandle && Bs->HandleProtocol &&
      Bs->HandleProtocol (St->ConsoleOutHandle, &GopGuid, (VOID **)&Gop) != EFI_SUCCESS)
    Gop = NULL;
  if (!Gop && Bs->LocateProtocol &&
      Bs->LocateProtocol (&GopGuid, NULL, (VOID **)&Gop) != EFI_SUCCESS)
    Gop = NULL;
  if (Bs->CreateEvent (EVT_TIMER, TPL_CALLBACK, NULL, NULL, &Event) != EFI_SUCCESS || !Event)
    return EFI_DEVICE_ERROR;
  ReadBasic (&Cpu);
  CpuReport (&Early, &Cpu, FALSE);
  Status = Display (St, Gop, &Early);
  if (Status == EFI_SUCCESS)
    Status = PauseForPhoto (Bs, Event, 2);
  if (Status == EFI_SUCCESS) {
    ReadExtended (&Cpu);
    Observed = Bs->GetMemoryMap (&Size, (EFI_MEMORY_DESCRIPTOR *)Buffer, &Key, &Stride, &Version);
    if (Observed == EFI_SUCCESS)
      Observed = Summarize (Buffer, Size, Stride, Version, &Map);
    CpuReport (&Report, &Cpu, TRUE);
    MapReport (&Report, &Map, Observed);
    Status = Display (St, Gop, &Report);
    if (Status == EFI_SUCCESS)
      Status = PauseForPhoto (Bs, Event, HOLD_SECONDS);
  }
  if (Bs->CloseEvent (Event) != EFI_SUCCESS)
    return EFI_DEVICE_ERROR;
  if (Status != EFI_SUCCESS)
    return Status;
  return EFI_ERROR (Observed) || Observed == EFI_SUCCESS ? Observed : EFI_DEVICE_ERROR;
}
