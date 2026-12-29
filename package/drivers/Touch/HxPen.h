/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Opt-in HX83121A V2 coordinate decoder for dagu. Source for the V2 layout and ranges:
 * MiCode/Xiaomi_Kernel_OpenSource @ 2f4aa27840d3b7bb61454de676f044fa0dd942c1
 * drivers/input/touchscreen/hxchipset/himax_common.c:1284-1297,2453-2465,
 * 2511-2535,2884-2916. This helper never accesses the bus or submits HID. */
#ifndef DAGU_HX_PEN_H
#define DAGU_HX_PEN_H

#include "types.h"
#include "DaguTouchBoard.h"

#define HX_PEN_DISABLED  0u
#define HX_PEN_FORMAT_V2 2u

typedef enum {
    HX_PEN_INVALID = 0,  /* Unknown layout, invalid input or ambiguous sample. */
    HX_PEN_LEAVE,        /* Tool out of range. Only emit if previously in range. */
    HX_PEN_HOVER,        /* In range, no contact, zero pressure. */
    HX_PEN_CONTACT       /* Tip in contact, independent of finger count. */
} HxPenState;

typedef struct {
    HxPenState state;
    UINT16 x;
    UINT16 y;
    UINT16 pressure;
    INT8 tiltX;
    INT8 tiltY;
    UINT8 buttons;       /* bit 0 = BTN_STYLUS, bit 1 = BTN_STYLUS2 */
} HxPenSample;

static inline UINT16 hx_pen_be16(const UINT8 *bytes)
{
    return (UINT16)(((UINT16)bytes[0] << 8) | bytes[1]);
}

static inline INT32 hx_pen_signed_byte(UINT8 value)
{
    return value < 128u ? (INT32)value : (INT32)value - 256;
}

/* Keep this disabled until the owner selects a known layout. The caller
 * supplies the existing transport's normal-frame verdict. Never infer V2
 * from the size or the finger count. For ordinary coordinates (diag_cmd=0),
 * himax_common.c:2051-2058 accepts selectors 0 and 15 in byte 52.
 * The only pen data used are bytes 56..63 and bits 0..2 of byte 64. */
static inline HxPenSample hx83121_pen_decode(const UINT8 *packet, UINTN length,
                                             UINT32 format, BOOL normalFrame)
{
    HxPenSample next = { HX_PEN_INVALID, 0, 0, 0, 0, 0, 0 };
    if (!packet || length != 68u || format != HX_PEN_FORMAT_V2 || !normalFrame)
        return next;
    const UINT8 selector = (UINT8)(packet[52] >> 4);
    if (selector != 0u && selector != 15u) return next;

    const UINT16 x = hx_pen_be16(packet + 56u);
    const UINT16 y = hx_pen_be16(packet + 58u);
    if (x >= DAGU_TOUCH_MAX_X || y >= DAGU_TOUCH_MAX_Y) {
        next.state = HX_PEN_LEAVE;
        return next;
    }

    const UINT16 pressure = hx_pen_be16(packet + 60u);
    const INT32 tiltX = hx_pen_signed_byte(packet[62]);
    const INT32 tiltY = hx_pen_signed_byte(packet[63]);
    const UINT8 flags = packet[64] & 7u;
    const BOOL hover = (flags & 1u) != 0u;

    /* Local conservative policy. Zero-filled unused pen data is ambiguous
     * with a zero-pressure tip at the origin. Never synthesize that click.
     * Published Linux axis bounds are not evidence for wrapping or clipping. */
    if (!x && !y && !pressure && !tiltX && !tiltY && !flags) return next;
    if (tiltX < -60 || tiltX > 60 || tiltY < -60 || tiltY > 60 ||
        (!hover && pressure > 4095u)) return next;

    next.state = hover ? HX_PEN_HOVER : HX_PEN_CONTACT;
    next.x = x;
    next.y = y;
    next.pressure = hover ? (UINT16)0 : pressure;
    next.tiltX = (INT8)tiltX;
    next.tiltY = (INT8)tiltY;
    next.buttons = (UINT8)(flags >> 1);
    return next;
}

/* Compare against the last successfully submitted sample. The owner must
 * handle transport loss/reset separately and release a stale tool on timeout. */
static inline BOOL hx83121_pen_has_change(const HxPenSample *committed,
                                          const HxPenSample *next)
{
    if (!next || next->state == HX_PEN_INVALID) return 0;
    const BOOL active = committed && (committed->state == HX_PEN_CONTACT ||
                                      committed->state == HX_PEN_HOVER);
    if (next->state == HX_PEN_LEAVE) return active;
    if (next->state != HX_PEN_HOVER && next->state != HX_PEN_CONTACT) return 0;
    return !active || next->state != committed->state ||
           next->x != committed->x || next->y != committed->y ||
           next->pressure != committed->pressure || next->tiltX != committed->tiltX ||
           next->tiltY != committed->tiltY || next->buttons != committed->buttons;
}

#endif /* DAGU_HX_PEN_H */
