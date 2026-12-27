# SPDX-License-Identifier: BSD-2-Clause-Patent
"""A freestanding SEC/DXE trace overlay for the native dagu framebuffer.

Call DaguTracePanel(Code, Failed) with a decimal checkpoint from 00 to 99.
Read with the white line underneath the number. A red X to its right is a
checked failure. The fixed panel covers x=[432,1168), y=[1040,1520).

Framebuffer samples avoid mutable globals shared across firmware modules.
After the initial black fill, only changed segments normally need stores.
The marks are best effort. A later console or splash can cover them, and a
partial overwrite between samples can escape detection. No delay is added.
"""

PANEL = r'''
STATIC
__attribute__((noinline))
VOID
DaguTracePanel (UINT32 Code, UINT32 Failed)
{
  // Seven segments in a,b,c,d,e,f,g order. Coordinates are relative
  // to a digit's top left corner, with four pixels between strokes.
  STATIC const UINT32 Masks[10] = {
    0x3FU, 0x06U, 0x5BU, 0x4FU, 0x66U, 0x6DU, 0x7DU, 0x07U, 0x7FU, 0x6FU
  };
  STATIC const UINT32 Segments[7][4] = {
    {  24U,   0U, 152U,  32U },
    { 168U,  36U,  32U, 128U },
    { 168U, 204U,  32U, 128U },
    {  24U, 336U, 152U,  32U },
    {   0U, 204U,  32U, 128U },
    {   0U,  36U,  32U, 128U },
    {  24U, 168U, 152U,  32U }
  };
  volatile UINT32 *Pixels;
  UINT32 Fresh;
  UINT32 Digit;
  UINT32 Mask;
  UINT32 Bit;
  UINT32 Start;
  UINT32 Width;
  UINT32 Height;
  UINT32 Color;
  UINT32 X;
  UINT32 Y;

  if (Code > 99U) {
    return;
  }
  Pixels = (volatile UINT32 *)(UINTN)0x9C000000ULL;
  // The underline doubles as a repaint indicator after SEC clears the
  // splash. Check black margins too, so an all-white frame is not a hit.
  Fresh = (Pixels[1480U * 1600U + 576U] != 0x00FFFFFFU) ||
          (Pixels[1480U * 1600U + 1023U] != 0x00FFFFFFU) ||
          (Pixels[1040U * 1600U + 432U] != 0U) ||
          (Pixels[1519U * 1600U + 1167U] != 0U);
  if (Fresh) {
    for (Y = 1040U; Y < 1520U; ++Y) {
      for (X = 432U; X < 1168U; ++X) {
        Pixels[Y * 1600U + X] = 0U;
      }
    }
    for (Y = 1472U; Y < 1488U; ++Y) {
      for (X = 576U; X < 1024U; ++X) {
        Pixels[Y * 1600U + X] = 0x00FFFFFFU;
      }
    }
  }
  for (Digit = 0; Digit < 2U; ++Digit) {
    Mask = Masks[(Digit == 0U) ? Code / 10U : Code % 10U];
    for (Bit = 0; Bit < 7U; ++Bit) {
      Color = ((Mask & (1U << Bit)) != 0U) ? 0x00FFFFFFU : 0U;
      Start = (1072U + Segments[Bit][1]) * 1600U + 576U + 248U * Digit + Segments[Bit][0];
      Width = Segments[Bit][2];
      Height = Segments[Bit][3];
      if (Fresh ? (Color == 0U) :
          ((Pixels[Start] == Color) &&
           (Pixels[Start + (Height - 1U) * 1600U + Width - 1U] == Color))) {
        continue;
      }
      for (Y = 0; Y < Height; ++Y) {
        for (X = 0; X < Width; ++X) {
          Pixels[Start + Y * 1600U + X] = Color;
        }
      }
    }
  }
  // The X leaves the digits and underline intact even in monochrome.
  Color = (Failed != 0U) ? 0x00FF0000U : 0U;
  if ((Pixels[1256U * 1600U + 1096U] != Color) ||
      (Pixels[1200U * 1600U + 1040U] != Color)) {
    for (Y = 0; Y < 112U; ++Y) {
      for (X = 0; X < 112U; ++X) {
        Pixels[(1200U + Y) * 1600U + 1040U + X] =
          (((X + 10U >= Y) && (Y + 10U >= X)) ||
           ((X + Y >= 101U) && (X + Y <= 121U))) ? Color : 0U;
      }
    }
  }
  __asm__ __volatile__ ("dsb sy" ::: "memory");
}
'''
