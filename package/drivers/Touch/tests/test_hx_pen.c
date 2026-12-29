/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Synthetic post-transport samples only. No device, file or HID access. */
#include <stdio.h>
#include "HxPen.h"

static UINT32 checks;
#define CHECK(expr) do { ++checks; if (!(expr)) { \
    printf("FAIL test_hx_pen.c line %u\n", (UINT32)__LINE__); return 1; \
} } while (0)

static VOID put16(UINT8 *dest, UINT32 value)
{
    dest[0] = (UINT8)(value >> 8);
    dest[1] = (UINT8)value;
}

static HxPenSample sample(const UINT8 *data)
{
    return hx83121_pen_decode(data, 68u, HX_PEN_FORMAT_V2, 1);
}

/* Synthetic version of the nonzero + byte sum check at
 * himax_common.c:2034-2058. The last byte is a test-fixture adjustment
 * only. No assumption about where a controller stores its checksum. */
static BOOL sum_ok(const UINT8 *data, UINTN length)
{
    UINT8 sum = 0, any = 0;
    for (UINTN i = 0; i < length; ++i) {
        sum = (UINT8)(sum + data[i]);
        any |= data[i];
    }
    return any != 0 && sum == 0;
}

static VOID balance(UINT8 *data)
{
    UINT8 sum = 0;
    for (UINTN i = 0; i < 67u; ++i) sum = (UINT8)(sum + data[i]);
    data[67] = (UINT8)(0u - sum);
}

static int normal_frame_cases(void)
{
    UINT8 data[68] = { 0 };
    CHECK(!sum_ok(data, sizeof(data)));
    /* No fingers in either representation. The pen is still in contact. */
    for (UINT32 i = 0; i < 40u; ++i) data[i] = 0xffu;
    put16(data + 56, 100);
    put16(data + 58, 200);
    put16(data + 60, 123);
    data[64] = 2;
    balance(data);
    CHECK(sum_ok(data, sizeof(data)));
    const HxPenSample first = hx83121_pen_decode(data, sizeof(data), HX_PEN_FORMAT_V2,
                                                 sum_ok(data, sizeof(data)));
    CHECK(first.state == HX_PEN_CONTACT && first.buttons == 1u);
    data[52] = 0xff;
    balance(data);
    CHECK(sum_ok(data, sizeof(data)));
    const HxPenSample same = sample(data);
    CHECK(!hx83121_pen_has_change(&first, &same) && same.state == HX_PEN_CONTACT);

    /* Disabled or legacy handling must ignore even valid-looking V2 fields.
     * Missing or damaged input is not a physical release. */
    const HxPenSample disabled = hx83121_pen_decode(data, sizeof(data), HX_PEN_DISABLED, 1);
    CHECK(disabled.state == HX_PEN_INVALID && !hx83121_pen_has_change(&first, &disabled));
    CHECK(hx83121_pen_decode(data, sizeof(data), 1u, 1).state == HX_PEN_INVALID);
    CHECK(hx83121_pen_decode(data, 56u, HX_PEN_DISABLED, 1).state == HX_PEN_INVALID);
    data[56] ^= 0x80u;
    CHECK(!sum_ok(data, sizeof(data)));
    const HxPenSample corrupt = hx83121_pen_decode(data, sizeof(data), HX_PEN_FORMAT_V2,
                                                   sum_ok(data, sizeof(data)));
    CHECK(corrupt.state == HX_PEN_INVALID && !hx83121_pen_has_change(&first, &corrupt));
    data[56] ^= 0x80u;
    data[52] = 0x50;
    balance(data);
    CHECK(sum_ok(data, sizeof(data)) && sample(data).state == HX_PEN_INVALID);

    /* A side button transition alone must not be deduplicated. */
    data[52] = 0;
    data[64] = 0;
    balance(data);
    const HxPenSample released = sample(data);
    CHECK(sum_ok(data, sizeof(data)) && released.state == HX_PEN_CONTACT && !released.buttons);
    CHECK(hx83121_pen_has_change(&first, &released));
    CHECK(!hx83121_pen_has_change(&released, &released));
    return 0;
}

int main(void)
{
    UINT8 data[68] = { 0 };
    if (normal_frame_cases()) return 1;
    CHECK(DAGU_TOUCH_MAX_X == 12800u && DAGU_TOUCH_MAX_Y == 20480u);
    CHECK(hx83121_pen_decode(NULL, sizeof(data), 2u, 1).state == HX_PEN_INVALID);
    /* A nonempty finger packet with unused, all-zero pen fields is ambiguous. */
    data[52] = 1;
    CHECK(sample(data).state == HX_PEN_INVALID);
    data[52] = 0;
    put16(data + 56, 0x1234u);
    put16(data + 58, 0x4321u);
    put16(data + 60, 4095u);
    data[62] = (UINT8)-60;
    data[63] = 60;
    data[64] = 6;
    CHECK(hx83121_pen_decode(data, sizeof(data), 2u, 0).state == HX_PEN_INVALID);
    CHECK(hx83121_pen_decode(data, sizeof(data), HX_PEN_DISABLED, 1).state == HX_PEN_INVALID);
    CHECK(hx83121_pen_decode(data, (UINTN)-1, 2u, 1).state == HX_PEN_INVALID);
    for (UINT32 i = 0; i < 128u; ++i) {
        if (i != 68u) CHECK(hx83121_pen_decode(data, i, 2u, 1).state == HX_PEN_INVALID);
        if (i != 2u) CHECK(hx83121_pen_decode(data, sizeof(data), i, 1).state == HX_PEN_INVALID);
    }
    const HxPenSample down = sample(data);
    CHECK(down.state == HX_PEN_CONTACT && down.x == 0x1234u && down.y == 0x4321u);
    CHECK(down.tiltX == -60 && down.tiltY == 60 && down.pressure == 4095u && down.buttons == 3u);
    CHECK(hx83121_pen_has_change(NULL, &down));
    CHECK(!hx83121_pen_has_change(&down, &down));
    CHECK(!hx83121_pen_has_change(&down, NULL));
    for (UINT32 i = 0; i < 256u; ++i) {
        /* Normal coordinates accept selectors 0/F regardless of finger count.
         * No dependence on unknown flag bits or unused tail bytes. */
        data[52] = (UINT8)i;
        const HxPenSample selected = sample(data);
        CHECK(selected.state == ((i < 16u || i >= 240u) ? HX_PEN_CONTACT : HX_PEN_INVALID));
        data[52] = (UINT8)(i & 0x0fu);
        data[64] = (UINT8)(6u | (i & 0xf8u));
        data[65] = (UINT8)i;
        data[66] = (UINT8)(255u-i);
        data[67] = (UINT8)(i ^ 0x5au);
        const HxPenSample unaffected = sample(data);
        CHECK(unaffected.state == HX_PEN_CONTACT);
        CHECK(!hx83121_pen_has_change(&down, &unaffected));
        data[64] = (UINT8)i;
        const HxPenSample flags = sample(data);
        CHECK(flags.state == ((i & 1u) ? HX_PEN_HOVER : HX_PEN_CONTACT));
        CHECK(flags.buttons == ((i >> 1) & 3u));
        CHECK(flags.pressure == ((i & 1u) ? 0u : 4095u));
        data[64] = 6;
    }
    data[52] = 0xff;
    data[64] = 1u;
    const HxPenSample hover = sample(data);
    CHECK(hover.state == HX_PEN_HOVER && hover.pressure == 0u);
    CHECK(hx83121_pen_has_change(&down, &hover));
    CHECK(hx83121_pen_has_change(&hover, &down));
    const HxPenSample bad = hx83121_pen_decode(data, 0, 2u, 1);
    CHECK(!hx83121_pen_has_change(&down, &bad));
    CHECK(bad.x == 0u && bad.y == 0u && bad.pressure == 0u && bad.buttons == 0u);
    put16(data + 56, 0xffffu);
    put16(data + 58, 0xffffu);
    const HxPenSample leave = sample(data);
    CHECK(leave.state == HX_PEN_LEAVE && !leave.pressure && !leave.buttons && !leave.tiltX && !leave.tiltY);
    CHECK(!hx83121_pen_has_change(NULL, &leave));
    CHECK(hx83121_pen_has_change(&hover, &leave));
    CHECK(hx83121_pen_has_change(&down, &leave));
    CHECK(hx83121_pen_has_change(&down, &leave)); /* failed submission, retry */
    CHECK(!hx83121_pen_has_change(&leave, &leave));
    CHECK(hx83121_pen_has_change(&leave, &down));
    data[64] = 0;
    for (UINT32 i = 0; i < 65536u; ++i) {
        put16(data + 56, i);
        put16(data + 58, 1);
        const HxPenSample x = sample(data);
        CHECK(x.state == (i < 12800u ? HX_PEN_CONTACT : HX_PEN_LEAVE));
        CHECK(x.x == (i < 12800u ? i : 0u));
        put16(data + 56, 1);
        put16(data + 58, i);
        const HxPenSample y = sample(data);
        CHECK(y.state == (i < 20480u ? HX_PEN_CONTACT : HX_PEN_LEAVE));
        CHECK(y.y == (i < 20480u ? i : 0u));
    }
    put16(data + 58, 1);
    for (UINT32 i = 0; i < 65536u; ++i) {
        put16(data + 60, i);
        const HxPenSample force = sample(data);
        CHECK(force.state == (i <= 4095u ? HX_PEN_CONTACT : HX_PEN_INVALID));
        CHECK(force.pressure == (i <= 4095u ? i : 0u));
        data[64] = 1;
        const HxPenSample h = sample(data);
        CHECK(h.state == HX_PEN_HOVER && h.pressure == 0u);
        data[64] = 0;
    }
    put16(data + 60, 1);
    for (UINT32 i = 0; i < 256u; ++i) {
        const INT32 expected = i < 128u ? (INT32)i : (INT32)i - 256;
        const BOOL inRange = expected >= -60 && expected <= 60;
        for (UINT32 axis = 0; axis < 2u; ++axis) {
            data[62] = data[63] = 0;
            data[62u + axis] = (UINT8)i;
            const HxPenSample tilt = sample(data);
            CHECK(tilt.state == (inRange ? HX_PEN_CONTACT : HX_PEN_INVALID));
            CHECK((axis ? tilt.tiltY : tilt.tiltX) == (inRange ? expected : 0));
        }
    }
    put16(data + 56, 0);
    put16(data + 58, 0);
    data[62] = data[63] = 0;
    CHECK(sample(data).state == HX_PEN_CONTACT); /* valid origin with pressure */
    put16(data + 60, 0);
    CHECK(sample(data).state == HX_PEN_INVALID);
    data[64] = 1;
    CHECK(sample(data).state == HX_PEN_HOVER);
    printf("PASS %u synthetic HX83121A V2 checks\n", checks);
    return 0;
}
