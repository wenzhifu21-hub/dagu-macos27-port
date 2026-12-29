/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#ifndef DAGU_EFI_REPORT_H
#define DAGU_EFI_REPORT_H

#include "snapshot.h"

#define COLS 40U
#define LINES 20U
#define HOLD_SECONDS 45U

typedef struct {
  CHAR8 Text[LINES][COLS + 1];
  UINTN Count;
  UINTN Column;
  BOOLEAN Failed;
} REPORT;

STATIC VOID
Put (REPORT *R, CHAR8 Ch)
{
  if (R->Count >= LINES || R->Column >= COLS || Ch < 32 || Ch > 126) {
    R->Failed = TRUE;
    return;
  }
  R->Text[R->Count][R->Column++] = Ch;
  R->Text[R->Count][R->Column] = 0;
}

STATIC VOID
Add (REPORT *R, CONST CHAR8 *S)
{
  while (*S)
    Put (R, *S++);
}

STATIC VOID
Line (REPORT *R, CONST CHAR8 *S)
{
  Add (R, S);
  if (R->Column == 0 || R->Count >= LINES)
    R->Failed = TRUE;
  else
    ++R->Count;
  R->Column = 0;
}

STATIC VOID
Number (REPORT *R, UINT64 V, UINTN Base, UINTN Width)
{
  CONST CHAR8 *Digits = "0123456789ABCDEF";
  CHAR8 A[20];
  UINTN I = 0;
  do {
    A[I++] = Digits[V % Base];
    V /= Base;
  } while (V || I < Width);
  while (I)
    Put (R, A[--I]);
}

STATIC VOID Hex (REPORT *R, UINT64 V) { Number (R, V, 16, 1); }
STATIC VOID Dec (REPORT *R, UINT64 V) { Number (R, V, 10, 1); }
STATIC CONST CHAR8 *
Flag (FEATURE Value)
{
  return Value == IdYes ? "YES" : (Value == IdNo ? "NO" : "?");
}

/* Detect transcription mistakes in photographs. CRC32 over every ASCII
 * line followed by one LF, up to but excluding the CRC line itself. */
STATIC UINT32
ReportCrc (CONST REPORT *R)
{
  UINT32 C = 0xffffffffU;
  for (UINTN I = 0; I < R->Count; ++I) {
    CONST CHAR8 *P = R->Text[I];
    for (;;) {
      C ^= (UINT32)(*P ? *P : '\n');
      for (UINTN Bit = 0; Bit < 8; ++Bit)
        C = (C >> 1) ^ ((C & 1) ? 0xedb88320U : 0);
      if (!*P++)
        break;
    }
  }
  return C ^ 0xffffffffU;
}

STATIC VOID
BandLine (REPORT *R, CONST CHAR8 *Label, CONST BAND *B)
{
  Add (R, Label);
  if (B->Bytes == 0) {
    Line (R, "NONE");
    return;
  }
  Hex (R, B->Start);
  Add (R, "-");
  Hex (R, B->End);
  Line (R, "");
}

STATIC VOID
RegisterLine (REPORT *R, CONST CHAR8 *Name, UINT64 Value)
{
  Add (R, Name);
  Number (R, Value, 16, 16);
  Line (R, "");
}

STATIC VOID
CpuReport (REPORT *R, CONST CPU_SNAPSHOT *C, BOOLEAN Complete)
{
  Line (R, "DAGU 07 / EFI / BOOT CPU ONLY");
  Add (R, "EL"); Dec (R, C->El); Add (R, " MIDR "); Number (R, C->Midr, 16, 8);
  Line (R, "");
  RegisterLine (R, "ISAR1 ", C->Isar1);
  if (Complete)
    RegisterLine (R, "ISAR2 ", C->Isar2);
  else
    Line (R, "ISAR2 PENDING");
  RegisterLine (R, "MMFR0 ", C->Mmfr0);
  if (Complete) {
    Add (R, "PAUTH ADDR "); Add (R, Flag (AuthField (C, FALSE)));
    Add (R, " GENERIC "); Line (R, Flag (AuthField (C, TRUE)));
  } else {
    Line (R, "READING CPU IDS");
  }
  Add (R, "PAGE 4K "); Add (R, Flag (PageField (C, FALSE)));
  Add (R, " 16K "); Line (R, Flag (PageField (C, TRUE)));
  Add (R, "COUNTER "); Dec (R, C->Counter); Line (R, " HZ");
}

STATIC VOID
MapReport (REPORT *R, CONST MAP_SNAPSHOT *M, EFI_STATUS Status)
{
  if (Status != EFI_SUCCESS) {
    RegisterLine (R, "MAP ERROR ", Status);
    Line (R, "NO MEMORY RESULT");
  } else {
    Add (R, "MAP "); Dec (R, M->Count); Line (R, " / END EXCLUSIVE / KIB");
    BandLine (R, "LOW  ", &M->Low);
    BandLine (R, "HIGH ", &M->High);
    Add (R, "LOW "); Dec (R, M->Low.Bytes / 1024); Add (R, " HIGH ");
    Dec (R, M->High.Bytes / 1024); Line (R, "");
    Add (R, "V6 C1004000 6G HEAD FREE "); Line (R, M->HeadFree ? "YES" : "NO");
    Add (R, "USABLE "); Dec (R, M->Usable / 1024); Add (R, " SLOTS "); Dec (R, M->Slots);
    Line (R, "");
    Add (R, "GAPS "); Dec (R, M->Gaps / 1024); Add (R, " OTHER ");
    Dec (R, M->Other / 1024); Line (R, "");
    Add (R, "AFTER EXCLUSIONS "); Dec (R, (WINDOW_BYTES - M->Excluded) / 1024);
    Line (R, "");
    Add (R, "FIRST "); Hex (R, M->First); Add (R, "+"); Hex (R, M->FirstSize);
    Line (R, "");
    Add (R, "BEST "); Hex (R, M->Best); Add (R, " FREE+LDR ");
    Dec (R, M->BestBytes / 1024); Line (R, "");
  }
  Line (R, "SNAPSHOT ONLY / NO XNU");
  UINT32 Crc = ReportCrc (R);
  Add (R, "CRC32 "); Number (R, Crc, 16, 8);
  Add (R, " / MENU IN "); Dec (R, HOLD_SECONDS); Line (R, " S");
}
#endif
