/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#ifndef DAGU_MAC_SCREEN_H
#define DAGU_MAC_SCREEN_H

#include "types.h"
#include "DaguHidReport.h"
#include "DaguDigitizerDescriptor.h"
#include "../Display/DaguPanelGeometry.h"
#include "../Display/DaguGopMapping.h"

static_assert(DAGU_TOUCH_HID_FINGERS == HX83121_MAX_POINTS && DAGU_TOUCH_HID_FINGERS == 10u);
static_assert(dagu_panel_dot_pitch(DAGU_TOUCH_PANEL_W, DAGU_TOUCH_PANEL_H) == 243u);
static constexpr UINT8 kDaguScreenDescriptor[] = { DAGU_SCREEN_COLLECTION };

// Match NativeLegacyDisplay::containerID in the pinned UniXNU GopFramebuffer.
// Use the little-endian first eight bytes of /chosen/unique-chip-id or zero.
// Never wait for the framebuffer on the boot path or log a device identifier.
static inline VOID dagu_screen_uuid(UINT64 seed, CHAR8 (&text)[37])
{
    constexpr CHAR8 label[] = "builtin-display-container";
    constexpr CHAR8 hex[] = "0123456789ABCDEF";
    constexpr UINT64 prime = 0x100000001b3ULL;
    UINT64 hash = 0xcbf29ce484222325ULL;
    for (UINT32 i = 0; i < 8; ++i) {
        hash = (hash ^ (UINT8)seed) * prime;
        seed >>= 8;
    }
    UINT32 offset = 0;
    for (UINT32 half = 0; half < 2; ++half) {
        for (UINT32 i = 0; i < sizeof(label) - 1; ++i) hash = (hash ^ (UINT8)label[i]) * prime;
        hash = (hash ^ half) * prime;
        for (UINT32 i = 0; i < 8; ++i) {
            UINT8 byte = (UINT8)(hash >> (8u * i));
            const UINT32 index = 8u * half + i;
            if (index == 6) byte = (UINT8)((byte & 15u) | 0x50u);
            if (index == 8) byte = (UINT8)((byte & 63u) | 0x80u);
            if (index == 4 || index == 6 || index == 8 || index == 10) text[offset++] = '-';
            text[offset++] = hex[byte >> 4];
            text[offset++] = hex[byte & 15u];
        }
    }
    text[offset] = 0;
}

static inline bool dagu_screen_mode(UINT64 width, UINT64 height, UINT64 depth, UINT64 rotation,
                                    UINT64 stride, UINT64 physical, UINT64 offset = 0, UINT64 capacity = 0)
{
    DaguDisplayMode mode = {};
    return width == DAGU_TOUCH_PANEL_W && height == DAGU_TOUCH_PANEL_H && depth == 32u &&
           !rotation && dagu_gop_record_mode(&mode, physical, width, height, stride, offset, capacity);
}

// Only an event service below this exact HID instance may be tied to the display.
template <class Service>
static inline bool dagu_screen_owns(Service *owner, Service *service)
{
    if (!owner || !service || owner == service) return false;
    for (UINT32 depth = 0; depth < 6; ++depth) {
        service = service->getProvider();
        if (!service) return false;
        if (service == owner) return true;
    }
    return false;
}

static inline bool dagu_screen_valid(const HxTouchFrame &frame)
{
    UINT32 count = 0, seen = 0;
    for (const HxTouchPoint &point : frame.points) {
        if (!point.down) continue;
        if (point.down != 1u || !point.id || point.id > HX83121_MAX_POINTS ||
            point.x > DAGU_TOUCH_MAX_X + DAGU_TOUCH_EDGE_SLACK ||
            point.y > DAGU_TOUCH_MAX_Y + DAGU_TOUCH_EDGE_SLACK) return false;
        const UINT32 bit = 1u << point.id;
        if (seen & bit) return false;
        seen |= bit;
        ++count;
    }
    return count == frame.count;
}

// The SPI thread is the only caller. Bind each physical gesture to exactly one
// recipient. A rematch, a failed lift or a late publication must never start a
// second gesture at the same position. Service ID zero selects the pointer.
struct DaguMacContactRoute {
    bool active;
    bool muted;
    bool cancelPending;
    UINT64 service;

    template <class Submit>
    INT32 dispatch(const HxTouchFrame &frame, bool reset, UINT64 published, Submit submit)
    {
        const bool valid = dagu_screen_valid(frame);
        const bool end = reset || (valid && !frame.count);
        if (!active) {
            if (end) return 0;
            active = true;
            service = published;
        }
        if (service && service != published) muted = true;
        if (!muted) {
            cancelPending = cancelPending || reset || !valid;
            const INT32 result = submit(service, cancelPending);
            if (result) return result;  // keep even a partially sent mouse press on its original device
            if (cancelPending) muted = true;
        }
        if (end) *this = {};
        return 0;
    }
};

#endif /* DAGU_MAC_SCREEN_H */
