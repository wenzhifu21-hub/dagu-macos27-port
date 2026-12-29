/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Synthetic ordinary-input fixtures. No external data or device handles. */
#include "Nanosic803.h"
#if __STDC_HOSTED__
#include <stdio.h>
#endif

#define ALL (N803_KEYS | N803_CONSUMER | N803_MOUSE | N803_PAD)
static UINT32 checks;
#define CHECK(v) do { ++checks; if (!(v)) return __LINE__; } while (0)
static UINT8 packet[68];
static N803Batch batch;
static N803Held empty;

static VOID clear(UINT8 id)
{
    for (UINT32 i = 0; i < 68; ++i) packet[i] = 0;
    packet[0] = 0x57;
    packet[2] = 0x39;
    packet[3] = id;
}

static VOID put(UINT8 *p, UINT32 n)
{
    p[0] = (UINT8)n;
    p[1] = (UINT8)(n >> 8);
}

static N803Status decode(VOID)
{
    return n803_decode(packet, sizeof packet, 1, ALL, &batch);
}

static int framing(VOID)
{
    clear(5);
    CHECK(decode() == N803_OK && batch.count == 1);
    CHECK(n803_decode(packet, 68, 1, N803_OFF, &batch) == N803_DISABLED && !batch.count);
    CHECK(n803_decode(packet, 68, 1, 16, &batch) == N803_ARGUMENT);
    CHECK(n803_decode(NULL, 68, 1, ALL, &batch) == N803_ARGUMENT);
    CHECK(n803_decode(packet, 68, 1, ALL, NULL) == N803_ARGUMENT);
    CHECK(n803_decode(packet, 68, 0, ALL, &batch) == N803_INCOMPLETE);
    CHECK(n803_decode(packet, (UINTN)-1, 1, ALL, &batch) == N803_INCOMPLETE);
    for (UINT32 n = 0; n < 256u; ++n) {
        if (n != 68u) CHECK(n803_decode(packet, n, 1, ALL, &batch) == N803_INCOMPLETE);
        packet[0] = (UINT8)n;
        CHECK(decode() == (n == 0x57 ? N803_OK : N803_ENVELOPE));
        packet[0] = 0x57;
        packet[1] = (UINT8)n;
        CHECK(decode() == N803_OK); /* no sequence semantics assumed */
        packet[2] = (UINT8)n;
        const BOOL marker = n == 0x39 || n == 0x4a || n == 0x5b || n == 0x6c;
        CHECK(decode() == (marker ? N803_OK : N803_ENVELOPE));
        packet[2] = 0x39;
        packet[3] = (UINT8)n;
        const BOOL known = n == 5 || n == 6 || n == 2 || n == 0x19;
        CHECK(decode() == (!n ? N803_NO_INPUT : known ? N803_OK : N803_UNSUPPORTED));
        packet[3] = 5;
    }
    /* Construct every reachable report boundary, then try each normal report.
     * Only zero-valued released records are used as synthetic prefixes. */
    const UINT8 ids[] = {5, 6, 2, 0x19};
    const UINT8 widths[] = {9, 5, 8, 21};
    UINT8 prefix[66] = {0};
    for (UINT32 pos = 1; pos <= 65; ++pos) {
        for (UINT8 j = 0; j < 4; ++j) {
            if (pos == widths[j] || (pos > widths[j] && prefix[pos-widths[j]])) {
                prefix[pos] = (UINT8)(j + 1);
                break;
            }
        }
    }
    for (UINT32 pos = 0; pos < 65; ++pos) {
        if (pos && !prefix[pos]) continue;
        clear(0);
        for (UINT32 at = pos; at; ) {
            const UINT8 j = (UINT8)(prefix[at] - 1);
            at -= widths[j];
            packet[3+at] = ids[j];
        }
        for (UINT8 i = 0; i < 4; ++i) {
            packet[3+pos] = ids[i];
            if (widths[i] <= 65u - pos) {
                CHECK(decode() == N803_OK && batch.count > 0 && batch.count <= 13);
                CHECK(batch.reports[batch.count-1].id == ids[i]);
            } else {
                CHECK(decode() == N803_SHORT && !batch.count && !batch.reports[0].id);
            }
        }
        packet[3+pos] = 0x7f;
        CHECK(decode() == N803_UNSUPPORTED && !batch.count && !batch.reports[0].id);
    }
    clear(0);
    for (UINT32 i = 0; i < 13u; ++i) packet[3+5*i] = 6;
    CHECK(decode() == N803_OK && batch.count == 13u);
    packet[67] = 1;
    CHECK(decode() == N803_INVALID && batch.count == 0);
    clear(5);
    packet[67] = 5;
    CHECK(decode() == N803_INVALID && !batch.count); /* nonzero after padding */
    /* Filtering consumer events must not hide undocumented trailing data. */
    clear(5);
    packet[12] = 6;
    packet[15] = 1;
    CHECK(n803_decode(packet, 68, 1, N803_KEYS, &batch) == N803_INVALID && !batch.count);
    packet[15] = 0;
    packet[17] = 0xfe;
    CHECK(n803_decode(packet, 68, 1, N803_KEYS, &batch) == N803_UNSUPPORTED && !batch.count);
    return 0;
}

static int keyboards(VOID)
{
    clear(5);
    UINT8 *key = packet + 3;
    for (UINT32 n = 0; n < 256u; ++n) {
        key[1] = (UINT8)n;
        for (UINT32 j = 3; j < 9u; ++j) {
            key[j] = (UINT8)n;
            const BOOL valid = !n || (n >= 4 && n <= 164);
            CHECK(decode() == (valid ? N803_OK : N803_INVALID));
            if (valid) {
                const N803Keys *keys = &batch.reports[0].data.keys;
                CHECK(keys->modifiers == n && keys->count == (n != 0));
                CHECK(keys->usages[0] == n);
            }
            key[j] = 0;
        }
    }
    key[2] = 1;
    CHECK(decode() == N803_INVALID);
    key[2] = 0;
    for (UINT32 i = 0; i < 6; ++i) key[3+i] = (UINT8)(9-i);
    CHECK(decode() == N803_OK && batch.reports[0].data.keys.count == 6);
    for (UINT32 i = 0; i < 6; ++i) CHECK(batch.reports[0].data.keys.usages[i] == 4+i);
    N803Held committed, next;
    CHECK(n803_step(&empty, &batch.reports[0], &committed));
    for (UINT32 i = 0; i < 6; ++i) key[3+i] = (UINT8)(4+i);
    CHECK(decode() == N803_OK && !n803_step(&committed, &batch.reports[0], &next));
    key[8] = 4;
    CHECK(decode() == N803_INVALID && !batch.count);
    clear(6);
    for (UINT32 i = 0; i < 65536u; ++i) {
        put(packet + 4, i);
        CHECK(decode() == (i <= 0x380u ? N803_OK : N803_INVALID));
        if (i <= 0x380u) CHECK(batch.reports[0].data.consumer == i);
    }
    put(packet+4, 1);
    for (UINT32 i = 6; i < 8; ++i) {
        packet[i] = 1;
        CHECK(decode() == N803_INVALID);
        packet[i] = 0;
    }
    return 0;
}

static int mouse(VOID)
{
    clear(2);
    for (UINT32 n = 0; n < 256u; ++n) {
        packet[4] = (UINT8)n;
        CHECK(decode() == (n < 32 ? N803_OK : N803_INVALID));
        if (n < 32) CHECK(batch.reports[0].data.mouse.buttons == n);
    }
    packet[4] = 0;
    for (UINT32 axis = 0; axis < 3; ++axis) {
        for (UINT32 i = 0; i < 65536u; ++i) {
            put(packet+5+2*axis, i);
            CHECK(decode() == N803_OK);
            const INT32 value = (INT32)i - (i >= 32768 ? 65536 : 0);
            const N803Mouse *r = &batch.reports[0].data.mouse;
            CHECK(r->dx == (!axis ? value : 0));
            CHECK(r->dy == (axis == 1 ? value : 0));
            CHECK(r->wheel == (axis == 2 ? value : 0));
        }
        put(packet+5+2*axis, 0);
    }
    return 0;
}

static int pad(VOID)
{
    clear(0x19);
    UINT8 *p = packet+3;
    for (UINT32 i = 0; i < 256; ++i) {
        p[1] = (UINT8)i;
        CHECK(decode() == (i <= 3 ? N803_OK : N803_INVALID));
    }
    p[1] = 3;
    p[20] = 1;
    for (UINT32 slot = 0; slot < 3; ++slot) {
        UINT8 *s = p+2+6*slot;
        s[1] = 7;
        for (UINT32 i = 0; i < 256; ++i) {
            s[0] = (UINT8)i;
            CHECK(decode() == (i == 7 ? N803_OK : N803_INVALID));
        }
        s[0] = 7;
        for (UINT32 i = 0; i < 65536u; ++i) {
            put(s+2, i);
            CHECK(decode() == (i <= 2560 ? N803_OK : N803_INVALID));
            if (i <= 2560) CHECK(batch.reports[0].data.pad.points[0].x == i);
            put(s+2, 0);
            put(s+4, i);
            CHECK(decode() == (i <= 1600 ? N803_OK : N803_INVALID));
            if (i <= 1600) CHECK(batch.reports[0].data.pad.points[0].y == i);
            put(s+4, 0);
        }
        s[0] = s[1] = 0;
    }
    for (UINT8 i = 0; i < 3; ++i) {
        p[2+6*i] = 7;
        p[3+6*i] = (UINT8)(2-i);
        put(p+4+6*i, (UINT32)i*1280);
        put(p+6+6*i, (UINT32)i*800);
    }
    for (UINT32 n = 0; n < 256u; ++n) {
        p[20] = (UINT8)n;
        CHECK(decode() == (n == 3u ? N803_OK : N803_INVALID));
    }
    p[20] = 3;
    CHECK(decode() == N803_OK && batch.reports[0].data.pad.count == 3);
    for (UINT32 j = 0; j < 3; ++j) {
        const N803Contact *c = &batch.reports[0].data.pad.points[j];
        CHECK(c->id == j && c->x == 1280u*(2u-j) && c->y == 800u*(2u-j));
    }
    p[15] = 2;
    CHECK(decode() == N803_INVALID);
    clear(0x19);
    p[3] = 5;
    CHECK(decode() == N803_INVALID);
    return 0;
}

static int transitions(VOID)
{
    clear(5);
    packet[4] = 8;
    packet[6] = 4;
    packet[12] = 6;
    packet[13] = 1;
    packet[17] = 2;
    packet[18] = 5;
    put(packet+23, 65535);
    packet[25] = 0x19;
    packet[26] = 3;
    packet[27] = 7;
    packet[28] = 2;
    packet[45] = 1;
    for (UINT32 channels = 1; channels <= ALL; ++channels) {
        CHECK(n803_decode(packet, 68, 1, channels, &batch) == N803_OK);
        UINT32 expected = 0;
        for (UINT32 i = 0; i < 4; ++i) expected += (channels >> i) & 1u;
        CHECK(batch.count == expected);
    }
    CHECK(decode() == N803_OK && batch.count == 4);
    N803Held committed = empty, next;
    const UINT8 ids[] = {5, 6, 2, 0x19};
    for (UINT8 i = 0; i < 4; ++i) {
        CHECK(batch.reports[i].id == ids[i]);
        CHECK(n803_step(&committed, &batch.reports[i], &next));
        committed = next;
        CHECK(n803_step(&committed, &batch.reports[i], &next) == (i == 2));
    }
    CHECK(committed.keys.modifiers == 8 && committed.keys.usages[0] == 4);
    CHECK(committed.consumer == 1 && committed.mouseButtons == 5);
    CHECK(committed.pad.count == 1 && committed.pad.buttons == 3);
    CHECK(!n803_step(&committed, &batch.reports[0], &committed));
    N803Report zero;
    for (UINT32 i = 0; i < 4; ++i) {
        CHECK(n803_release_next(&committed, &zero) && zero.id == ids[i]);
        CHECK(n803_step(&committed, &zero, &next));
        if (i == 2) CHECK(!zero.data.mouse.dx && !zero.data.mouse.dy && !zero.data.mouse.wheel);
        /* First submission failed. Rebuild from the last successful state. */
        CHECK(n803_release_next(&committed, &zero) && zero.id == ids[i]);
        CHECK(n803_step(&committed, &zero, &next));
        committed = next;
        CHECK(!n803_step(&committed, &zero, &next));
    }
    CHECK(!n803_release_next(&committed, &zero));
    clear(5);
    packet[6] = 4;
    packet[12] = 5;
    CHECK(decode() == N803_OK && batch.count == 2);
    CHECK(n803_step(&committed, &batch.reports[0], &next) && next.keys.count == 1);
    committed = next;
    CHECK(n803_step(&committed, &batch.reports[1], &next) && !next.keys.count);
    clear(2);
    CHECK(n803_decode(packet, 68, 1, N803_KEYS, &batch) == N803_NO_INPUT && !batch.count);
    return 0;
}

static int neutral_records(VOID)
{
    /* Retain holds in the other three channels. Real neutral records are
     * different from missing channels, invalid frames and absent packets. */
    N803Held held = empty, next;
    N803Report release;
    clear(5);
    packet[4] = 1; /* modifier only */
    CHECK(decode() == N803_OK && n803_step(&held, &batch.reports[0], &next));
    held = next;
    clear(0x19);
    packet[4] = 2; /* touchpad button only */
    CHECK(decode() == N803_OK && n803_step(&held, &batch.reports[0], &next));
    held = next;
    clear(2);
    packet[4] = 1;
    CHECK(decode() == N803_OK && n803_step(&held, &batch.reports[0], &next));
    held = next;
    clear(6);
    put(packet+4, 0x380);
    CHECK(decode() == N803_OK && n803_step(&held, &batch.reports[0], &next));
    held = next;
    CHECK(held.keys.modifiers == 1 && held.pad.buttons == 2 &&
          held.mouseButtons == 1 && held.consumer == 0x380);
    clear(0);
    CHECK(decode() == N803_NO_INPUT && !batch.count);
    clear(5);
    packet[6] = 1;
    CHECK(decode() == N803_INVALID && !batch.count);
    CHECK(n803_release_next(&held, &release) && release.id == 5);
    clear(2);
    packet[4] = 1;
    for (UINT32 i = 0; i < 3; ++i) {
        put(packet+5+2*i, 1);
        CHECK(decode() == N803_OK);
        CHECK(n803_step(&held, &batch.reports[0], &next));
        held = next;
        CHECK(n803_step(&held, &batch.reports[0], &next));
        put(packet+5+2*i, 0);
    }
    CHECK(decode() == N803_OK && !n803_step(&held, &batch.reports[0], &next));
    const UINT8 ids[] = {0x19, 2, 6, 5};
    for (UINT32 i = 0; i < 4; ++i) {
        clear(ids[i]);
        CHECK(decode() == N803_OK && n803_step(&held, &batch.reports[0], &next));
        held = next;
        CHECK(!n803_step(&held, &batch.reports[0], &next));
        CHECK(!held.pad.buttons && held.mouseButtons == (i == 0));
        CHECK(held.consumer == (i < 2 ? 0x380 : 0) && held.keys.modifiers == (i < 3));
    }
    CHECK(!n803_release_next(&held, &release));
    CHECK(!n803_release_next(NULL, &release) && !n803_release_next(&held, NULL));
    CHECK(!n803_step(NULL, &release, &next) && !n803_step(&held, NULL, &next));
    CHECK(!n803_step(&held, &release, NULL));
    return 0;
}

int main(void)
{
    int rc = framing();
    if (!rc) rc = keyboards();
    if (!rc) rc = mouse();
    if (!rc) rc = pad();
    if (!rc) rc = transitions();
    if (!rc) rc = neutral_records();
#if __STDC_HOSTED__
    if (rc) printf("FAIL Nanosic 803 line %d\n", rc);
    else printf("PASS Nanosic 803: %u synthetic checks\n", checks);
#endif
    return rc ? 1 : 0;
}
