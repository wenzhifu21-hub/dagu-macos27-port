/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Ordinary HID input encoders only. No service creation, bus operations or output hooks. */
#ifndef DAGU_NANOSIC803_HID_H
#define DAGU_NANOSIC803_HID_H

#include "Nanosic803.h"

enum class N803Port : UINT8 { Keyboard, Pointer };
struct N803Descriptor {
    const UINT8 *bytes;
    UINT32 length;
};
struct N803HidReport {
    UINT8 bytes[21];
    UINT32 length;
};

namespace n803_hid {
// Separate keyboard + consumer and pointing devices. Never synthesize a
// keyboard power feature, key combination or a vendor-specific collection.
static constexpr UINT8 keyboard[] = {
    0x05,1, 0x09,6, 0xa1,1, 0x85,5,                     // Keyboard
    0x05,7, 0x19,0xe0, 0x29,0xe7, 0x15,0, 0x25,1,
    0x75,1, 0x95,8, 0x81,2, 0x75,8, 0x95,1, 0x81,3,
    0x19,0, 0x2a,0xa4,0, 0x15,0, 0x26,0xa4,0, 0x95,6, 0x81,0, 0xc0,
    0x05,0x0c, 0x09,1, 0xa1,1, 0x85,6,                 // Consumer Control
    0x19,0, 0x2a,0x80,3, 0x15,0, 0x26,0x80,3,
    0x75,16, 0x95,1, 0x81,0, 0xc0
};
static constexpr UINT8 mouse[] = {
    0x05,1, 0x09,2, 0xa1,1, 0x85,2, 0x09,1, 0xa1,0,
    0x05,9, 0x19,1, 0x29,5, 0x15,0, 0x25,1, 0x75,1, 0x95,5, 0x81,2,
    0x75,3, 0x95,1, 0x81,3,
    0x05,1, 0x09,0x30, 0x09,0x31, 0x09,0x38,            // X, Y, wheel
    0x16,0,0x80, 0x26,0xff,0x7f, 0x75,16, 0x95,3, 0x81,6, 0xc0, 0xc0
};

#define N803_HID_FINGER \
    0x05,0x0d, 0x09,0x22, 0xa1,2, \
    0x09,0x42, 0x09,0x32, 0x09,0x47, 0x15,0, 0x25,1, 0x75,1, 0x95,3, 0x81,2, \
    0x75,5, 0x95,1, 0x81,3, \
    0x09,0x51, 0x26,0xff,0, 0x75,8, 0x95,1, 0x81,2, \
    0x05,1, 0x09,0x30, 0x26,0x00,0x0a, 0x75,16, 0x81,2, \
    0x09,0x31, 0x26,0x40,0x06, 0x81,2, 0xc0

static constexpr UINT8 pad[] = {
    0x05,0x0d, 0x09,5, 0xa1,1, 0x85,0x19,                // Digitizers / Touch Pad
    0x05,9, 0x19,1, 0x29,2, 0x15,0, 0x25,1, 0x75,1, 0x95,2, 0x81,2,
    0x95,6, 0x81,3,
    N803_HID_FINGER, N803_HID_FINGER, N803_HID_FINGER,
    0x05,0x0d, 0x09,0x54, 0x15,0, 0x25,3, 0x75,8, 0x95,1, 0x81,2,
    0x09,0x55, 0xb1,2, 0xc0                             // Contact Count Maximum
};
#undef N803_HID_FINGER

static inline void put16(UINT8 *p, UINT16 value)
{
    p[0] = (UINT8)value;
    p[1] = (UINT8)(value >> 8);
}

static inline bool validPad(const N803Pad &p)
{
    if (p.count > 3 || p.buttons > 3) return false;
    for (UINT32 i = 0; i < p.count; ++i)
        if (p.points[i].x > 2560 || p.points[i].y > 1600 ||
            (i && p.points[i-1].id >= p.points[i].id)) return false;
    return true;
}

static inline const N803Contact *find(const N803Pad &p, UINT8 id)
{
    for (UINT32 i = 0; i < p.count && i < 3; ++i)
        if (p.points[i].id == id) return &p.points[i];
    return nullptr;
}

// Active and lifting records count. The caller separates conflicting
// replacements first, so there is always room for explicit old tip-ups.
static inline bool packPad(const N803Pad &old, const N803Pad &now, N803HidReport &out)
{
    if (!validPad(old) || !validPad(now)) return false;
    out.bytes[1] = now.buttons;
    UINT32 count = 0;
    for (UINT32 pass = 0; pass < 2; ++pass) {
        const N803Pad &points = pass ? old : now;
        for (UINT32 i = 0; i < points.count; ++i) {
            const N803Contact &c = points.points[i];
            if (pass && find(now, c.id)) continue;
            if (count == 3) return false;
            UINT8 *slot = out.bytes + 2 + 6*count++;
            slot[0] = pass ? 4u : 7u; // lifted contact keeps confidence, drops tip and range
            slot[1] = c.id;
            put16(slot+2, c.x);
            put16(slot+4, c.y);
        }
    }
    // Give padding slots distinct unused IDs even if a device uses ID zero.
    UINT8 candidate = 0;
    for (UINT32 i = count; i < 3; ++i) {
        while (find(now, candidate) || find(old, candidate)) ++candidate;
        out.bytes[3 + 6*i] = candidate++;
    }
    out.bytes[20] = (UINT8)count;
    out.length = 21;
    return true;
}
} // namespace n803_hid

static inline N803Descriptor n803_hid_descriptor(N803Port port, UINT32 channels)
{
    using namespace n803_hid;
    if (port == N803Port::Keyboard && channels && !(channels & ~(N803_KEYS | N803_CONSUMER)))
        return {keyboard, sizeof keyboard};
    if (port == N803Port::Pointer && channels == N803_MOUSE) return {mouse, sizeof mouse};
    if (port == N803Port::Pointer && channels == N803_PAD) return {pad, sizeof pad};
    return {};
}

static inline bool n803_pad_feature(UINT8 id, N803HidReport &out)
{
    out = {};
    if (id != 0x19) return false;
    out.bytes[0] = id;
    out.bytes[1] = 3;
    out.length = 2;
    return true;
}

// Accept only canonical reports from n803_decode or a locally constructed
// all-up. A malformed argument returns false and a zero-length output.
static inline bool n803_hid_encode(const N803Held &previous, const N803Report &r, N803HidReport &out)
{
    using namespace n803_hid;
    out = {};
    N803HidReport next = {};
    next.bytes[0] = r.id;
    switch (r.id) {
        case 5: {
            const auto &k = r.data.keys;
            if (k.count > 6) return false;
            next.bytes[1] = k.modifiers;
            for (UINT32 i = 0; i < k.count; ++i) {
                if (k.usages[i] < 4 || k.usages[i] > 0xa4 ||
                    (i && k.usages[i-1] >= k.usages[i])) return false;
                next.bytes[3+i] = k.usages[i];
            }
            next.length = 9;
            break;
        }
        case 6:
            if (r.data.consumer > 0x380) return false;
            put16(next.bytes+1, r.data.consumer);
            next.length = 3; // no undocumented wire suffix
            break;
        case 2: {
            const auto &m = r.data.mouse;
            if (m.buttons > 31) return false;
            next.bytes[1] = m.buttons;
            put16(next.bytes+2, (UINT16)m.dx);
            put16(next.bytes+4, (UINT16)m.dy);
            put16(next.bytes+6, (UINT16)m.wheel);
            next.length = 8;
            break;
        }
        case 0x19:
            if (!packPad(previous.pad, r.data.pad, next)) return false;
            break;
        default: return false;
    }
    out = next;
    return true;
}
#endif /* DAGU_NANOSIC803_HID_H */
