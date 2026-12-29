/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Standalone host candidate. Normal input shapes in MiCode/Xiaomi_Kernel_OpenSource
 * 2f4aa27840d3b7bb61454de676f044fa0dd942c1, drivers/input/keyboard/nanosic_driver/
 * nano_macro.h:37-42, nano_i2c.c:249-338, nano_input.h:7-237, nano_input.c:79-111.
 * No bus, HID delivery, logging, identifier capture, timer or persistent state. */
#ifndef DAGU_NANOSIC803_H
#define DAGU_NANOSIC803_H

#include "types.h"

#define N803_PACKET_BYTES 68u
#define N803_MAX_REPORTS 13u /* floor((68 - 3) / 5), a bound, not a claimed firmware limit */
#define N803_OFF       0u
#define N803_KEYS      1u
#define N803_CONSUMER  2u
#define N803_MOUSE     4u
#define N803_PAD       8u

#ifdef __cplusplus
#define N803_INIT {}
#else
#define N803_INIT {0}
#endif

typedef enum {
    N803_OK = 0, N803_DISABLED, N803_ARGUMENT, N803_INCOMPLETE,
    N803_ENVELOPE, N803_UNSUPPORTED, N803_SHORT, N803_INVALID, N803_NO_INPUT
} N803Status;

typedef struct {
    UINT8 modifiers;
    UINT8 count;
    UINT8 usages[6]; /* ordered, nonzero, unique */
} N803Keys;

typedef struct {
    UINT8 buttons;
    INT16 dx;
    INT16 dy;
    INT16 wheel;
} N803Mouse;

typedef struct {
    UINT8 id;
    UINT16 x;
    UINT16 y;
} N803Contact;

typedef struct {
    UINT8 buttons;
    UINT8 count;
    N803Contact points[3]; /* only complete, simultaneous synthetic samples */
} N803Pad;

typedef struct {
    UINT8 id;
    union {
        N803Keys keys;
        UINT16 consumer;
        N803Mouse mouse;
        N803Pad pad;
    } data;
} N803Report;

typedef struct {
    UINT8 count;
    N803Report reports[N803_MAX_REPORTS];
} N803Batch;

/* Only confirmed held state belongs here. Relative motion is never retained. */
typedef struct {
    N803Keys keys;
    UINT16 consumer;
    UINT8 mouseButtons;
    N803Pad pad;
} N803Held;

static inline UINT16 n803_u16(const UINT8 *p)
{
    return (UINT16)(p[0] | ((UINT16)p[1] << 8));
}

static inline INT16 n803_s16(const UINT8 *p)
{
    const UINT16 v = n803_u16(p);
    return (INT16)(v < 32768u ? (INT32)v : (INT32)v - 65536);
}

static inline BOOL n803_keys(const UINT8 *p, N803Keys *out)
{
    N803Keys keys = N803_INIT;
    if (p[2]) return 0;
    keys.modifiers = p[1];
    for (UINT32 i = 3; i < 9u; ++i) {
        const UINT8 usage = p[i];
        if (!usage) continue;
        if (usage < 4u || usage > 0xa4u) return 0; /* includes rollover errors */
        UINT32 j = keys.count;
        while (j && keys.usages[j - 1u] > usage) {
            keys.usages[j] = keys.usages[j - 1u];
            --j;
        }
        if (j && keys.usages[j - 1u] == usage) return 0;
        keys.usages[j] = usage;
        ++keys.count;
    }
    *out = keys;
    return 1;
}

static inline BOOL n803_pad(const UINT8 *p, N803Pad *out)
{
    N803Pad pad = N803_INIT;
    if (p[1] > 3u || p[20] > 3u) return 0;
    pad.buttons = p[1];
    for (UINT32 i = 0; i < 3u; ++i) {
        const UINT8 *slot = p + 2u + 6u * i;
        if (!slot[0]) {
            /* Do not mistake stale coordinates or unknown up conventions for an all-up. */
            if (slot[1] || slot[2] || slot[3] || slot[4] || slot[5]) return 0;
            continue;
        }
        if (slot[0] != 7u) return 0; /* tip, in range, valid, all other bits clear */
        const N803Contact contact = {slot[1], n803_u16(slot + 2), n803_u16(slot + 4)};
        if (contact.x > 2560u || contact.y > 1600u) return 0;
        UINT32 j = pad.count;
        while (j && pad.points[j - 1u].id > contact.id) {
            pad.points[j] = pad.points[j - 1u];
            --j;
        }
        if (j && pad.points[j - 1u].id == contact.id) return 0;
        pad.points[j] = contact;
        ++pad.count;
    }
    if (pad.count != p[20]) return 0;
    *out = pad;
    return 1;
}

/* Full ordinary input envelope only. The owner must independently establish
 * transport completion and select channels. No inference from device names.
 * Failure clears out, even after a valid prefix. Validate the entire envelope
 * before filtering disabled channels. Never interpret payloads of unknown IDs. */
static inline N803Status n803_decode(const UINT8 *p, UINTN length, BOOL complete,
                                      UINT32 enabled, N803Batch *out)
{
    N803Batch batch = N803_INIT;
    if (!out) return N803_ARGUMENT;
    *out = batch;
    if (!enabled) return N803_DISABLED;
    if (!p || (enabled & ~(N803_KEYS | N803_CONSUMER | N803_MOUSE | N803_PAD)))
        return N803_ARGUMENT;
    if (!complete || length != N803_PACKET_BYTES) return N803_INCOMPLETE;
    if (p[0] != 0x57u || (p[2] != 0x39u && p[2] != 0x4au && p[2] != 0x5bu && p[2] != 0x6cu))
        return N803_ENVELOPE;

    UINTN pos = 3;
    while (pos < length && p[pos]) {
        UINT32 size, channel;
        switch (p[pos]) {
            case 0x05: size = 9;  channel = N803_KEYS;     break;
            case 0x06: size = 5;  channel = N803_CONSUMER; break;
            case 0x02: size = 8;  channel = N803_MOUSE;    break;
            case 0x19: size = 21; channel = N803_PAD;      break;
            default: return N803_UNSUPPORTED;
        }
        if (size > length - pos) return N803_SHORT;
        const UINT8 *block = p + pos;
        pos += size;
        N803Report decoded = N803_INIT;
        N803Report *record = &decoded;
        record->id = block[0];
        switch (channel) {
            case N803_KEYS: {
                N803Keys keys;
                if (!n803_keys(block, &keys)) return N803_INVALID;
                record->data.keys = keys;
                break;
            }
            case N803_CONSUMER:
                if (block[3] || block[4] || n803_u16(block + 1) > 0x380u) return N803_INVALID;
                record->data.consumer = n803_u16(block + 1);
                break;
            case N803_MOUSE: {
                if (block[1] > 31u) return N803_INVALID;
                const N803Mouse motion = {block[1], n803_s16(block + 2),
                                         n803_s16(block + 4), n803_s16(block + 6)};
                record->data.mouse = motion;
                break;
            }
            case N803_PAD: {
                N803Pad pad;
                if (!n803_pad(block, &pad)) return N803_INVALID;
                record->data.pad = pad;
                break;
            }
            default: return N803_UNSUPPORTED;
        }
        if (enabled & channel) {
            if (batch.count >= N803_MAX_REPORTS) return N803_SHORT;
            batch.reports[batch.count++] = decoded;
        }
    }
    while (pos < length) if (p[pos++]) return N803_INVALID;
    if (!batch.count) return N803_NO_INPUT;
    *out = batch;
    return N803_OK;
}

/* Use only a record from a successful decode, in wire order. Pass a separate
 * next state and commit it only after successful delivery. Equal nonzero mouse
 * deltas remain distinct. A missing channel never releases another channel. */
static inline BOOL n803_step(const N803Held *before, const N803Report *record, N803Held *next)
{
    if (!before || !record || !next || before == next) return 0;
    *next = *before;
    switch (record->id) {
        case 0x05:
            next->keys = record->data.keys;
            if (before->keys.modifiers != next->keys.modifiers ||
                before->keys.count != next->keys.count) return 1;
            for (UINT32 i = 0; i < 6u; ++i)
                if (before->keys.usages[i] != next->keys.usages[i]) return 1;
            return 0;
        case 0x06:
            next->consumer = record->data.consumer;
            return before->consumer != next->consumer;
        case 0x02:
            next->mouseButtons = record->data.mouse.buttons;
            return before->mouseButtons != next->mouseButtons ||
                   record->data.mouse.dx || record->data.mouse.dy || record->data.mouse.wheel;
        case 0x19:
            next->pad = record->data.pad;
            if (before->pad.buttons != next->pad.buttons ||
                before->pad.count != next->pad.count) return 1;
            for (UINT32 i = 0; i < 3u; ++i) {
                const N803Contact *a = &before->pad.points[i];
                const N803Contact *b = &next->pad.points[i];
                if (a->id != b->id || a->x != b->x || a->y != b->y) return 1;
            }
            return 0;
        default: return 0;
    }
}

/* Explicit owner reset only. Return one neutral record at a time. Never retry
 * a movement or a press to clear held state. No state or timing is inferred. */
static inline BOOL n803_release_next(const N803Held *before, N803Report *out)
{
    if (!before || !out) return 0;
    N803Report record = N803_INIT;
    if (before->keys.modifiers || before->keys.count) {
        const N803Keys neutral = N803_INIT;
        record.id = 0x05;
        record.data.keys = neutral;
    } else if (before->consumer) {
        record.id = 0x06;
        record.data.consumer = 0;
    } else if (before->mouseButtons) {
        const N803Mouse neutral = N803_INIT;
        record.id = 0x02;
        record.data.mouse = neutral;
    } else if (before->pad.count || before->pad.buttons) {
        const N803Pad neutral = N803_INIT;
        record.id = 0x19;
        record.data.pad = neutral;
    }
    *out = record;
    return record.id != 0;
}

#undef N803_INIT
#endif /* DAGU_NANOSIC803_H */
