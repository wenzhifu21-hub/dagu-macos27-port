/* SPDX-License-Identifier: BSD-2-Clause-Patent
 * Ordinary UEFI memory-map observer, for standard isolated development VMs.
 * One GetMemoryMap snapshot and standard console input/output. No device access,
 * variable updates, image loading, memory probing, page-table inspection,
 * ExitBootServices, or fixed physical addresses.
 */
#include <Uefi.h>
#include "mapobs_page_plan.h"

#define MAP_BYTES (256U * 1024U)
#define MAX_DESCRIPTORS 2048U
#define FNV_OFFSET 0xcbf29ce484222325ULL
#define FNV_PRIME  0x100000001b3ULL

/* Statically owned and naturally 8-byte aligned: no allocation before/after
 * the observation. This storage belongs to the EFI application only. */
STATIC UINT64 mMapStorage[MAP_BYTES / sizeof (UINT64)];

STATIC CONST CHAR16 mHex[] = L"0123456789ABCDEF";

STATIC CHAR16 *
Append (CHAR16 *Out, CONST CHAR16 *Text)
{
  while (*Text != L'\0') {
    *Out++ = *Text++;
  }
  return Out;
}

STATIC CHAR16 *
Hex (CHAR16 *Out, UINT64 Value, UINTN Digits)
{
  /* Calls use 4, 8, or 16 digits. */
  while (Digits != 0) {
    --Digits;
    *Out++ = mHex[(Value >> (4 * Digits)) & 0xF];
  }
  return Out;
}

STATIC EFI_STATUS
Emit (EFI_SYSTEM_TABLE *St, CHAR16 *Line, CHAR16 *End)
{
  *End++ = L'\r';
  *End++ = L'\n';
  *End = L'\0';
  return St->ConOut->OutputString (St->ConOut, Line);
}

STATIC UINT64
Fold (UINT64 Check, UINT64 Value)
{
  /* Non-cryptographic transport checksum; values serialized little endian.
   * Deliberately no authentication or modification of firmware policy. */
  for (UINTN Index = 0; Index < 8; ++Index) {
    Check ^= Value & 0xFFU;
    Check *= FNV_PRIME;
    Value >>= 8;
  }
  return Check;
}

STATIC EFI_STATUS
FailReport (EFI_SYSTEM_TABLE *St, EFI_STATUS Why, UINTN Size)
{
  CHAR16 Line[80];
  CHAR16 *P = Append (Line, L"MAPOBS F ");
  P = Hex (P, (UINT64)Why, 16);
  P = Append (P, L" ");
  P = Hex (P, Size, 16);
  P = Append (P, L" INCOMPLETE");
  (VOID)Emit (St, Line, P);
  return Why;
}


#define WAIT_100NS (300ULL * 10000000ULL)
#define WAIT_SHORT_100NS (30ULL * 10000000ULL)

STATIC EFI_STATUS
PrintHeader(EFI_SYSTEM_TABLE *St, UINTN Count, UINTN Stride,
               UINTN Size, UINT32 Version)
{
    CHAR16 Line[80]; CHAR16 *P=Append(Line,L"MAPOBS B 0001 ");
    P=Hex(P,Count,8);P=Append(P,L" ");P=Hex(P,Stride,16);
    P=Append(P,L" ");P=Hex(P,Size,16);P=Append(P,L" ");P=Hex(P,Version,8);
    return Emit(St,Line,P);
}

STATIC EFI_STATUS
PrintPageHeader(EFI_SYSTEM_TABLE *St,CONST MapobsPagePlan *Plan,
                CONST MapobsView *View,UINT32 First,UINT32 End,UINT64 Check)
{
    CHAR16 Line[80];CHAR16 *P=Append(Line,L"MAPOBS P ");
    /* Page and index fields are hexadecimal, page numbers one-based. */
    P=Hex(P,View->current+1,4);P=Append(P,L"/");P=Hex(P,Plan->pages,4);
    P=Append(P,L" ");P=Hex(P,First,4);P=Append(P,L"-");P=Hex(P,End-1,4);
    P=Append(P,L" COUNT=");P=Hex(P,Plan->count,4);
    P=Append(P,L" HASH=");P=Hex(P,Check,16);
    return Emit(St,Line,P);
}

STATIC EFI_STATUS
PrintDescriptor(EFI_SYSTEM_TABLE *St, UINTN Index, UINTN Stride)
{
    CONST EFI_MEMORY_DESCRIPTOR *D =
       (CONST EFI_MEMORY_DESCRIPTOR *)((CONST UINT8 *)mMapStorage + Index*Stride);
    CHAR16 Line[80];CHAR16 *P=Append(Line,L"MAPOBS D ");
    P=Hex(P,Index,4);P=Append(P,L" ");P=Hex(P,D->Type,8);
    P=Append(P,L" ");P=Hex(P,D->PhysicalStart,16);
    P=Append(P,L" ");P=Hex(P,D->NumberOfPages,16);
    P=Append(P,L" ");P=Hex(P,D->Attribute,16);
    return Emit(St,Line,P);
}

STATIC EFI_STATUS
PrintFooter(EFI_SYSTEM_TABLE *St,BOOLEAN Last)
{
    CHAR16 Line[80];
    CHAR16 *P=Append(Line,Last?L"MAPOBS V P prev | F acknowledge finish | Q cancel":
                         L"MAPOBS V N next | P prev | Q cancel");
    return Emit(St,Line,P);
}

STATIC EFI_STATUS
PrintComplete(EFI_SYSTEM_TABLE *St,UINTN Count,UINT64 Check)
{
    CHAR16 Line[80];CHAR16 *P=Append(Line,L"MAPOBS E ");
    P=Hex(P,Count,8);P=Append(P,L" ");P=Hex(P,Check,16);
    P=Append(P,L" COMPLETE Q RETURN");
    return Emit(St,Line,P);
}

/* Wait only for normal UEFI console keystrokes. No memory probing or direct
 * hardware register access. Invalid keys do not reset the page timer.
 * Status must be EFI_SUCCESS exactly; warning is not a verified output. */
STATIC EFI_STATUS
WaitAction(EFI_SYSTEM_TABLE *St,EFI_EVENT Timer,CONST MapobsPagePlan *Plan,
           MapobsView *View,UINT64 Ticks,int *Action)
{
    EFI_BOOT_SERVICES *Bs=St->BootServices;
    EFI_EVENT Events[2]={St->ConIn->WaitForKey,Timer};
    EFI_STATUS S=Bs->SetTimer(Timer,TimerRelative,Ticks);
    if (S!=EFI_SUCCESS) return EFI_DEVICE_ERROR;
    for (;;) {
        EFI_INPUT_KEY Key;
        UINTN Index;
        S=Bs->WaitForEvent(2,Events,&Index);
        if (S!=EFI_SUCCESS) return EFI_DEVICE_ERROR;
        if (Index==1) return EFI_TIMEOUT;
        if (Index!=0) return EFI_DEVICE_ERROR;
        S=St->ConIn->ReadKeyStroke(St->ConIn,&Key);
        if (S==EFI_NOT_READY) continue;
        if (S!=EFI_SUCCESS) return EFI_DEVICE_ERROR;
        *Action=MapobsKey(Plan,View,Key.UnicodeChar);
        if (*Action!=MAPOBS_IGNORE) return EFI_SUCCESS;
    }
}

/* The last page and its trailer remain visible after explicit F. Q returns,
 * or a finite 30-second summary timeout returns. F, not timeout, is the
 * completion acknowledgment; the archived image/photos still must cover
 * every page and independently pass the checksum. */
STATIC VOID
HoldComplete(EFI_SYSTEM_TABLE *St,EFI_EVENT Timer)
{
    EFI_BOOT_SERVICES *Bs=St->BootServices;
    EFI_EVENT Events[2]={St->ConIn->WaitForKey,Timer};
    if(Bs->SetTimer(Timer,TimerRelative,WAIT_SHORT_100NS)!=EFI_SUCCESS)return;
    for(;;){
        EFI_INPUT_KEY Key;
        UINTN Index;
        EFI_STATUS S=Bs->WaitForEvent(2,Events,&Index);
        if(S!=EFI_SUCCESS||Index!=0)return;
        S=St->ConIn->ReadKeyStroke(St->ConIn,&Key);
        if(S==EFI_NOT_READY)continue;
        if(S!=EFI_SUCCESS||Key.UnicodeChar=='Q'||Key.UnicodeChar=='q')return;
    }
}

STATIC EFI_STATUS
EmitFailure(EFI_SYSTEM_TABLE *St,EFI_STATUS Why,UINTN Size,EFI_EVENT Timer)
{
    if(Timer!=NULL)(VOID)St->BootServices->CloseEvent(Timer);
    return FailReport(St,Why,Size);
}

EFI_STATUS EFIAPI efi_main(EFI_HANDLE Image,EFI_SYSTEM_TABLE *St)
{
    EFI_BOOT_SERVICES *Bs;
    EFI_STATUS S;
    EFI_EVENT Timer=NULL;
    UINTN Size=sizeof(mMapStorage),Key=0,Stride=0,Count,Columns,Rows;
    UINT32 Version=0;
    INT32 Mode;
    UINT64 Check=FNV_OFFSET;
    MapobsPagePlan Plan;
    MapobsView View={0,0,0,0};
    (VOID)Image;
    if(St==NULL||St->BootServices==NULL||St->ConOut==NULL||
       St->ConOut->OutputString==NULL)return EFI_UNSUPPORTED;
    Bs=St->BootServices;
    if(St->ConIn==NULL||St->ConIn->WaitForKey==NULL||
       St->ConIn->ReadKeyStroke==NULL||
       St->ConOut->Mode==NULL||St->ConOut->QueryMode==NULL||
       St->ConOut->ClearScreen==NULL||Bs->GetMemoryMap==NULL||
       Bs->CreateEvent==NULL||Bs->SetTimer==NULL||
       Bs->WaitForEvent==NULL||Bs->CloseEvent==NULL)
        return FailReport(St,EFI_UNSUPPORTED,0);
    Mode=St->ConOut->Mode->Mode;
    if(Mode<0)return FailReport(St,EFI_UNSUPPORTED,0);
    S=St->ConOut->QueryMode(St->ConOut,(UINTN)Mode,&Columns,&Rows);
    if(S!=EFI_SUCCESS||Columns<=MAPOBS_RECORD_COLUMNS||
       Rows<=MAPOBS_RESERVED_ROWS||Columns>0xffffffffu||Rows>0xffffffffu)
        return FailReport(St,EFI_UNSUPPORTED,0);

    /* Create the normal event before observing memory. The snapshot is
     * captured exactly once, into application-owned buffer, then retained. */
    S=Bs->CreateEvent(EVT_TIMER,0,NULL,NULL,&Timer);
    if(S!=EFI_SUCCESS||Timer==NULL)return FailReport(St,EFI_DEVICE_ERROR,0);
    S=Bs->GetMemoryMap(&Size,(EFI_MEMORY_DESCRIPTOR *)mMapStorage,&Key,&Stride,&Version);
    if(S!=EFI_SUCCESS)return EmitFailure(St,EFI_ERROR(S)?S:EFI_DEVICE_ERROR,Size,Timer);
    if(Size==0||Size>sizeof(mMapStorage)||Stride<sizeof(EFI_MEMORY_DESCRIPTOR)||
       (Stride&7u)!=0||Size%Stride!=0||Version!=EFI_MEMORY_DESCRIPTOR_VERSION)
        return EmitFailure(St,EFI_COMPROMISED_DATA,Size,Timer);
    Count=Size/Stride;
    if(Count>MAX_DESCRIPTORS||!MapobsPlan((uint32_t)Columns,(uint32_t)Rows,(uint32_t)Count,&Plan))
        return EmitFailure(St,EFI_BAD_BUFFER_SIZE,Size,Timer);

    /* Immutable report checksum before any page output, same original
     * little-endian field order as the validated streaming observer. */
    for(UINTN Index=0;Index<Count;++Index){
        CONST EFI_MEMORY_DESCRIPTOR *D=(CONST EFI_MEMORY_DESCRIPTOR *)
             ((CONST UINT8 *)mMapStorage+Index*Stride);
        Check=Fold(Check,Index);Check=Fold(Check,D->Type);
        Check=Fold(Check,D->PhysicalStart);Check=Fold(Check,D->NumberOfPages);
        Check=Fold(Check,D->Attribute);
    }

    for (;;) {
        uint32_t First,End;
        int Action;
        if(St->ConOut->Mode->Mode!=Mode||
           !MapobsBounds(&Plan,View.current,&First,&End)||
           St->ConOut->ClearScreen(St->ConOut)!=EFI_SUCCESS||
           PrintPageHeader(St,&Plan,&View,First,End,Check)!=EFI_SUCCESS||
           PrintHeader(St,Count,Stride,Size,Version)!=EFI_SUCCESS)
            return EmitFailure(St,EFI_DEVICE_ERROR,Size,Timer);
        for(uint32_t Index=First;Index<End;++Index)
            if(PrintDescriptor(St,Index,Stride)!=EFI_SUCCESS)
                return EmitFailure(St,EFI_DEVICE_ERROR,Size,Timer);
        if(PrintFooter(St,View.current+1u==Plan.pages)!=EFI_SUCCESS||
           !MapobsRendered(&Plan,&View))
            return EmitFailure(St,EFI_DEVICE_ERROR,Size,Timer);
        S=WaitAction(St,Timer,&Plan,&View,WAIT_100NS,&Action);
        if(S!=EFI_SUCCESS)return EmitFailure(St,S,Size,Timer);
        if(Action==MAPOBS_CANCEL)return EmitFailure(St,EFI_ABORTED,Size,Timer);
        if(Action==MAPOBS_FINISH){
            /* Reserved fifth row guarantees trailer does not force scroll.
             * All pages emitted successfully and manually acknowledged. */
            if(PrintComplete(St,Count,Check)!=EFI_SUCCESS)
                return EmitFailure(St,EFI_DEVICE_ERROR,Size,Timer);
            HoldComplete(St,Timer);
            (VOID)Bs->CloseEvent(Timer);
            return EFI_SUCCESS;
        }
        /* Redraw only after an explicit N or P. Other keys never advance. */
    }
}
