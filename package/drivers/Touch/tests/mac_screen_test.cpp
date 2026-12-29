// SPDX-License-Identifier: BSD-2-Clause-Patent
// No IOKit or hardware required. The two OS profiles share the finger report.
#include "../DaguMacScreen.h"
#if __STDC_HOSTED__
#include <stdio.h>
#define CHECK(x) do { if (!(x)) { printf("FAIL line %d: %s\n", __LINE__, #x); return 1; } } while (0)
#else
#define CHECK(x) do { if (!(x)) return __LINE__; } while (0)
#endif

static bool uuidMatches(UINT64 seed, const CHAR8 *expected)
{
    CHAR8 result[37];
    dagu_screen_uuid(seed, result);
    for (UINT32 i = 0; i < sizeof(result); ++i)
        if (result[i] != expected[i]) return false;
    return true;
}

struct Node {
    Node *parent;
    Node *getProvider() { return parent; }
};

static HxTouchFrame sample(UINT32 mask, bool reversed = false)
{
    HxTouchFrame f = {};
    for (UINT32 i = 0; i < 10; ++i) {
        if (!(mask & (1u << i))) continue;
        ++f.count;
        HxTouchPoint &p = f.points[reversed ? 9u - i : i];
        p.down = 1;
        p.id = (UINT8)(i + 1);
        p.x = (UINT16)(i * 1400u + reversed);
        p.y = (UINT16)(i * 2100u + reversed);
    }
    return f;
}

static UINT32 bits(UINT32 mask)
{
    UINT32 count = 0;
    while (mask) {
        mask &= mask - 1;
        ++count;
    }
    return count;
}

static int testTransitions()
{
    // Every possible previous set and replacement set. Reorder slots, change
    // positions and check every idle ID, ongoing touch and explicit tip-up.
    for (UINT32 before = 0; before < 1024; ++before) {
        const HxTouchFrame first = sample(before);
        DaguHidTouchState empty = {}, committed = {};
        UINT8 bytes[62] = {};
        CHECK(dagu_hid_touch_pack(&empty, &first, bytes, sizeof bytes, &committed, nullptr) == first.count);
        for (UINT32 after = 0; after < 1024; ++after) {
            const HxTouchFrame frame = sample(after, true);
            CHECK(dagu_screen_valid(frame));
            DaguHidTouchState next = {};
            UINT32 tips = 0;
            const UINT32 slots = dagu_hid_touch_pack(&committed, &frame, bytes, sizeof bytes, &next, &tips);
            CHECK(slots == bits(before | after));
            CHECK(tips == bits(before & ~after));
            CHECK(next.count == frame.count && committed.count == first.count);
            if (!slots) continue;
            CHECK(bytes[0] == 3 && bytes[61] == slots);
            UINT32 seen = 0;
            for (UINT32 j = 0; j < 10; ++j) {
                const UINT8 *record = bytes + 1 + 6 * j;
                CHECK(record[1] >= 1 && record[1] <= 10);
                const UINT32 index = record[1] - 1;
                const UINT32 bit = 1u << index;
                CHECK(!(seen & bit));
                seen |= bit;
                const UINT32 down = (after & bit) ? 1u : 0u;
                CHECK(record[0] == (down ? 3 : (before & bit) ? 2 : 0));
                const UINT32 x = record[2] | (record[3] << 8);
                const UINT32 y = record[4] | (record[5] << 8);
                CHECK(x == (record[0] ? (index * 1400u + down) * 32767u / 12799u : 0u));
                CHECK(y == (record[0] ? (index * 2100u + down) * 32767u / 20479u : 0u));
            }
            CHECK(seen == 1023u);
        }
    }
    return 0;
}

int main()
{
    static_assert(sizeof kDaguScreenDescriptor == 632 && DAGU_TOUCH_HID_REPORT_BYTES == 62);
    // Finger collection from the pre-split iPadOS descriptor.
    UINT32 hash = 2166136261u;
    for (UINT8 b : kDaguScreenDescriptor) hash = (hash ^ b) * 16777619u;
    CHECK(hash == 0xf25b2c01u);
    CHECK(uuidMatches(0, "2FF8CF9B-F12E-5990-8E08-C41910E3203D"));
    CHECK(uuidMatches(1, "0EE807E9-2A7F-5F83-83ED-041BA0984A6F"));
    CHECK(uuidMatches(~0ULL, "37B91B5F-1F44-5924-8699-8631BD597EF6"));
    constexpr UINT64 pa = 0x80000000u;
    CHECK(dagu_screen_mode(1600, 2560, 32, 0, 6400, pa));
    CHECK(dagu_screen_mode(1600, 2560, 32, 0, 8192, pa));
    CHECK(!dagu_screen_mode(1600, 2560, 32, 0, 6400, 0));
    CHECK(!dagu_screen_mode(1600, 2560, 32, 0, 6400, pa + 2));
    CHECK(!dagu_screen_mode(1600, 2560, 32, 0, 6400, pa, 4));
    CHECK(!dagu_screen_mode(1600, 2560, 32, 0, 6400, pa, 0, 16383999u));
    CHECK(dagu_screen_mode(1600, 2560, 32, 0, 6400, pa, 0, 16384000u));
    CHECK(!dagu_screen_mode(2560, 1600, 32, 0, 10240, pa));
    CHECK(!dagu_screen_mode(1600, 2560, 32, 1, 6400, pa));
    CHECK(!dagu_screen_mode(1600, 2560, 16, 0, 6400, pa));
    CHECK(!dagu_screen_mode(1600, 2560, 32, 0, 6396, pa));
    CHECK(!dagu_screen_mode(1600, 2560, 32, 0, 6401, pa));
    CHECK(!dagu_screen_mode(1600, 2560, 32, 0, (1ULL << 32) + 6400, pa));
    Node parents[8] = {};
    for (int i = 1; i < 8; ++i) parents[i].parent = &parents[i - 1];
    Node keyboard = {&parents[0]};
    CHECK(!dagu_screen_owns(&parents[0], &parents[0]));
    CHECK(dagu_screen_owns(&parents[1], &parents[3]));
    CHECK(!dagu_screen_owns(&parents[1], &keyboard));
    CHECK(dagu_screen_owns(&parents[0], &parents[6]));
    CHECK(!dagu_screen_owns(&parents[0], &parents[7]));
    parents[3].parent = &parents[4];
    CHECK(!dagu_screen_owns(&parents[1], &parents[4]));

    const HxTouchFrame down = sample(1), empty = {}, two = sample(3);
    HxTouchFrame bad = two;
    bad.points[0].id = 2;
    CHECK(!dagu_screen_valid(bad));
    bad = down;
    bad.points[0].id = 0;
    CHECK(!dagu_screen_valid(bad));
    bad.points[0].id = 11;
    CHECK(!dagu_screen_valid(bad));
    bad = down;
    bad.points[0].x = 12807;
    bad.points[0].y = 20487;
    CHECK(dagu_screen_valid(bad));
    bad.points[0].y++;
    CHECK(!dagu_screen_valid(bad));
    bad = down;
    bad.count = 0;
    CHECK(!dagu_screen_valid(bad));

    DaguMacContactRoute route = {};
    UINT64 last = 0;
    UINT32 calls = 0;
    bool canceled = false;
    INT32 rc = 0;
    auto submit = [&](UINT64 id, bool cancel) -> INT32 {
        ++calls;
        last = id;
        canceled = cancel;
        return rc;
    };
    CHECK(!route.dispatch(empty, false, 0, submit) && calls == 0);
    CHECK(!route.dispatch(down, false, 0, submit) && !last);
    CHECK(!route.dispatch(two, false, 91, submit) && !last);
    rc = -7;
    CHECK(route.dispatch(empty, false, 91, submit) == rc && !last && route.active);
    rc = 0;
    CHECK(!route.dispatch(empty, true, 91, submit) && !last && canceled && !route.active);
    CHECK(!route.dispatch(two, false, 91, submit) && last == 91 && !canceled);
    UINT32 previous = calls;
    CHECK(!route.dispatch(down, false, 0, submit) && route.muted && calls == previous);
    CHECK(!route.dispatch(down, false, 92, submit) && calls == previous);
    CHECK(!route.dispatch(empty, false, 92, submit) && !route.active && calls == previous);
    CHECK(!route.dispatch(down, false, 92, submit) && last == 92);
    rc = -1;
    CHECK(route.dispatch(bad, false, 92, submit) == rc && canceled && !route.muted);
    rc = 0;
    CHECK(!route.dispatch(two, false, 92, submit) && canceled && route.muted);
    CHECK(!route.dispatch(empty, false, 92, submit) && !route.active);
    CHECK(!route.dispatch(two, false, 92, submit) && last == 92 && !canceled);
    rc = -2;
    CHECK(route.dispatch(empty, false, 92, submit) == rc && route.active);
    rc = 0;
    CHECK(!route.dispatch(empty, true, 92, submit) && canceled && !route.active);
    CHECK(!route.dispatch(down, false, 0, submit) && last == 0 && !canceled);
    CHECK(!testTransitions());
#if __STDC_HOSTED__
    printf("PASS: direct HID descriptor, display binding, gesture routing and 1048576 contact transitions\n");
#endif
    return 0;
}
