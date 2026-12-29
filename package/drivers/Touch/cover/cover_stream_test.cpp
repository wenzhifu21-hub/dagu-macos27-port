// SPDX-License-Identifier: BSD-2-Clause-Patent
// In-memory HID sink. All fixtures are synthetic; no operating-system input APIs.
#include "Nanosic803Stream.h"
#if __STDC_HOSTED__
#include <stdio.h>
#endif

static UINT32 checks;
#define CHECK(x) do { ++checks; if (!(x)) return __LINE__; } while (0)
constexpr auto keys = N803Port::Keyboard, point = N803Port::Pointer;
constexpr UINT64 keyService = 0x100000001ull, padService = 0x200000001ull;
constexpr UINT32 keyMask = N803_KEYS | N803_CONSUMER;

struct Packet {
    UINT8 b[68] = {0x57, 0, 0x39, 5};
    Packet() { b[12] = 6; b[17] = 2; b[25] = 0x19; }
    void finger(UINT8 slot, UINT8 id, UINT16 x, UINT16 y)
    {
        UINT8 *p = b + 27 + 6*slot;
        p[0] = 7; p[1] = id;
        p[2] = (UINT8)x; p[3] = (UINT8)(x >> 8);
        p[4] = (UINT8)y; p[5] = (UINT8)(y >> 8);
        if (b[45] <= slot) b[45] = (UINT8)(slot + 1);
    }
};

struct Event {
    N803Port port;
    UINT64 service;
    UINT32 length;
    UINT8 b[21];
};

struct Rig {
    N803Stream stream;
    Event events[32] = {};
    unsigned count = 0, failAt = 0;
    bool malformed = false, nested = false;

    INT32 operator()(N803Port port, UINT64 service, const UINT8 *data, UINT32 length)
    {
        if (count >= ARRAY_SIZE(events) || !data || !length || length > 21 || !service) {
            malformed = true;
            return -1;
        }
        Event &event = events[count++];
        event.port = port;
        event.service = service;
        event.length = length;
        for (UINT32 i = 0; i < length; ++i) event.b[i] = data[i];
        if (nested) {
            nested = false;
            if (stream.detach(port, service) || stream.suspend(0, *this) ||
                stream.bind(port, service, keyMask) || stream.fault(0, *this) || stream.tick(0, *this))
                malformed = true;
        }
        return failAt == count ? -1 : 0;
    }

    bool push(UINT64 ms, const Packet &packet, bool complete = true)
    {
        return stream.receive(stream.generation(), ms, packet.b, sizeof packet.b, complete, *this);
    }
    bool begin(UINT32 mode = N803_PAD)
    {
        return stream.bind(keys, keyService, keyMask) && stream.bind(point, padService, mode) &&
               push(0, Packet{}) && !count && stream.ready() == (keyMask | mode);
    }
    bool matches(unsigned n, UINT8 id, UINT32 length, UINT64 recipient) const
    {
        if (malformed || n >= count) return false;
        const auto &e = events[n];
        return e.port == (id == 5 || id == 6 ? keys : point) && e.service == recipient &&
               e.length == length && e.b[0] == id;
    }
};

struct Shape {
    UINT32 input[26] = {}, feature[26] = {};
    UINT32 collections = 0, axes = 0;
    bool read(N803Descriptor desc)
    {
        UINT32 size = 0, repeat = 0, id = 0, depth = 0, limit = 0;
        for (UINT32 pos = 0; pos < desc.length; ) {
            const UINT8 tag = desc.bytes[pos++];
            const UINT32 width = (tag & 3) == 3 ? 4u : (tag & 3);
            if (width > desc.length - pos || tag == 0xfe) return false;
            UINT32 value = 0;
            for (UINT32 i = 0; i < width; ++i) value |= (UINT32)desc.bytes[pos++] << (8*i);
            switch (tag & 0xfc) {
                case 0x04: if (value >= 0xff00u) return false; break;
                case 0x24: limit = value; break;
                case 0x74: size = value; break;
                case 0x84: id = value; if (!id || id >= ARRAY_SIZE(input)) return false; break;
                case 0x94: repeat = value; break;
                case 0xa0: if (!depth++) ++collections; break;
                case 0xc0: if (!depth) return false; --depth; break;
                case 0x80:
                    if (!depth || !id || !size || !repeat) return false;
                    if (id == 2 && size == 16 && (value != 6 || repeat != 3 || limit != 32767)) return false;
                    if (id == 0x19 && size == 16) {
                        if (limit != ((axes & 1u) ? 1600u : 2560u) || repeat != 1) return false;
                        ++axes;
                    }
                    input[id] += size * repeat;
                    break;
                case 0xb0:
                    if (id != 0x19 || limit != 3) return false;
                    feature[id] += size * repeat;
                    break;
                case 0x90: return false; // no Output reports
            }
        }
        return collections && !depth;
    }
};

static int descriptors()
{
    Shape keyboard, mouse, pad;
    CHECK(keyboard.read(n803_hid_descriptor(keys, keyMask)));
    CHECK(keyboard.collections == 2 && keyboard.input[5] == 64 && keyboard.input[6] == 16);
    CHECK(mouse.read(n803_hid_descriptor(point, N803_MOUSE)));
    CHECK(mouse.collections == 1 && mouse.input[2] == 56);
    CHECK(pad.read(n803_hid_descriptor(point, N803_PAD)));
    CHECK(pad.collections == 1 && pad.input[0x19] == 160 && pad.feature[0x19] == 8 && pad.axes == 6);
    CHECK(!n803_hid_descriptor(keys, N803_OFF).length);
    CHECK(!n803_hid_descriptor(point, N803_MOUSE | N803_PAD).length);
    CHECK(!n803_hid_descriptor(point, N803_KEYS).length);
    N803HidReport out;
    CHECK(n803_pad_feature(0x19, out) && out.length == 2 && out.bytes[0] == 0x19 && out.bytes[1] == 3);
    CHECK(!n803_pad_feature(5, out) && !out.length);
    N803Report r = {};
    r.id = 5; r.data.keys = {};
    r.data.keys.count = 7;
    CHECK(!n803_hid_encode({}, r, out) && !out.length);
    r.data.keys.count = 1; r.data.keys.usages[0] = 1;
    CHECK(!n803_hid_encode({}, r, out) && !out.length);
    r.id = 6; r.data.consumer = 0x381;
    CHECK(!n803_hid_encode({}, r, out) && !out.length);
    r.id = 2; r.data.mouse = {32, 0, 0, 0};
    CHECK(!n803_hid_encode({}, r, out) && !out.length);
    r.id = 0x19; r.data.pad = {}; r.data.pad.count = 4;
    CHECK(!n803_hid_encode({}, r, out) && !out.length);
    r.id = 0xff;
    CHECK(!n803_hid_encode({}, r, out) && !out.length);
    return 0;
}

static int coldAndRelative()
{
    Rig r;
    Packet p;
    p.b[4] = 2; p.b[6] = 4;
    p.b[13] = 0x80; p.b[14] = 3;
    p.b[18] = 31; p.b[20] = 128; p.b[21] = 255; p.b[22] = 127; p.b[23] = p.b[24] = 255;
    p.finger(0, 2, 100, 200);
    CHECK(!r.push(0, p));
    CHECK(!r.stream.bind(keys, 0, keyMask));
    CHECK(!r.stream.bind(keys, keyService, N803_PAD));
    CHECK(r.stream.bind(keys, keyService, keyMask));
    CHECK(!r.stream.bind(point, keyService, N803_MOUSE));
    CHECK(!r.stream.bind(point, padService, N803_PAD | N803_MOUSE));
    CHECK(r.stream.bind(point, padService, N803_MOUSE));
    CHECK(!r.stream.bind(point, padService, N803_PAD));
    CHECK(r.push(1, p) && !r.stream.ready() && !r.count);
    CHECK(r.push(2, {}) && r.stream.ready() == (keyMask | N803_MOUSE));
    const UINT64 token = r.stream.generation();
    CHECK(r.stream.bind(keys, keyService, keyMask) && token == r.stream.generation());
    r.nested = true;
    CHECK(r.push(3, p) && r.count == 3 && !r.nested && !r.malformed);
    CHECK(r.matches(0, 5, 9, keyService) && r.events[0].b[1] == 2 && r.events[0].b[3] == 4);
    CHECK(r.matches(1, 6, 3, keyService) && r.events[1].b[1] == 128 && r.events[1].b[2] == 3);
    CHECK(r.matches(2, 2, 8, padService));
    for (unsigned i = 0; i < 8; ++i) CHECK(r.events[2].b[i] == p.b[17+i]);
    CHECK(r.push(4, p) && r.count == 4 && r.matches(3, 2, 8, padService));
    CHECK(r.push(5, {}) && r.count == 7);
    CHECK(r.matches(4, 5, 9, keyService) && !r.events[4].b[1] && !r.events[4].b[3]);
    CHECK(r.matches(5, 6, 3, keyService) && !r.events[5].b[1] && !r.events[5].b[2]);
    CHECK(r.matches(6, 2, 8, padService));
    for (unsigned i = 1; i < 8; ++i) CHECK(!r.events[6].b[i]);
    CHECK(r.push(6, {}) && r.count == 7);
    return 0;
}

static int gaps()
{
    Rig r;
    CHECK(r.begin());
    Packet p;
    p.b[26] = 3;
    p.finger(0, 0, 0, 0);
    p.finger(1, 255, 2560, 1600);
    CHECK(r.push(1, p) && r.count == 1 && r.matches(0, 0x19, 21, padService));
    CHECK(r.events[0].b[1] == 3 && r.events[0].b[20] == 2);
    CHECK(n803_u16(r.events[0].b+10) == 2560 && n803_u16(r.events[0].b+12) == 1600);
    p.finger(0, 0, 301, 0);
    CHECK(r.push(61, p) && r.count == 2); // exactly 60 ms
    p.finger(0, 0, 451, 150);
    CHECK(r.push(122, p) && r.count == 3); // exactly 300 counts
    p.finger(0, 0, 602, 300);
    CHECK(r.push(183, p) && r.count == 5); // 61 ms and 301 counts
    const auto &lift = r.events[3];
    CHECK(lift.b[1] == 3 && lift.b[20] == 2 && lift.b[2] == 7 && lift.b[3] == 255);
    CHECK(lift.b[8] == 4 && lift.b[9] == 0 && n803_u16(lift.b+10) == 451 && n803_u16(lift.b+12) == 150);
    CHECK(r.events[4].b[2] == 7 && r.events[4].b[3] == 0 && n803_u16(r.events[4].b+4) == 602);
    CHECK(r.stream.tick(10000, r) && r.count == 5); // quiet press survives
    CHECK(r.push(10001, p) && r.count == 5);
    p.finger(0, 0, 1200, 300);
    CHECK(r.push(10002, p) && r.count == 6); // same sample refreshed the clock
    CHECK(r.push(10003, {}) && r.count == 7);
    CHECK(r.events[6].b[2] == 4 && r.events[6].b[8] == 4 && !r.events[6].b[1]);
    CHECK(r.push(10004, {}) && r.count == 7);
    return 0;
}

static int lifecycle()
{
    Rig r;
    CHECK(r.begin());
    Packet p;
    p.b[6] = 4; p.b[13] = 1; p.finger(0, 2, 11, 12);
    const UINT64 token = r.stream.generation();
    CHECK(r.push(1, p) && r.count == 3);
    r.failAt = 4;
    CHECK(!r.stream.suspend(2, r) && r.count == 6);
    CHECK(r.stream.suspended() && !r.stream.ready() && r.stream.pending() == N803_KEYS);
    CHECK(!r.stream.resume() && !r.push(3, p));
    CHECK(!r.stream.tick(0, r) && r.count == 6); // rollback cannot make a retry due
    CHECK(!r.stream.tick(9, r) && r.count == 6);
    r.failAt = 7;
    CHECK(!r.stream.tick(10, r) && !r.stream.tick(17, r) && r.count == 7);
    CHECK(r.stream.tick(18, r) && r.count == 8);
    constexpr unsigned releases[] = {3u, 6u, 7u};
    for (unsigned i : releases) {
        CHECK(r.matches(i, 5, 9, keyService));
        for (unsigned j = 1; j < 9; ++j) CHECK(!r.events[i].b[j]);
    }
    CHECK(r.stream.resume() && !r.stream.suspended());
    CHECK(!r.stream.receive(token, 19, p.b, sizeof p.b, true, r));
    CHECK(r.push(20, p) && r.count == 8);
    CHECK(r.push(21, {}) && r.push(22, p) && r.count == 11);
    r.failAt = 14;
    CHECK(!r.push(23, {}) && r.stream.pending() == N803_PAD);
    CHECK(!r.stream.detach(point, keyService));
    CHECK(!r.stream.bind(point, padService+1, N803_PAD));
    const UINT64 old = r.stream.generation();
    CHECK(r.stream.detach(point, padService) && !r.stream.pending());
    constexpr UINT64 replacement = padService + (1ull << 32);
    CHECK(r.stream.bind(point, replacement, N803_PAD));
    CHECK(!r.stream.detach(point, padService));
    CHECK(!r.stream.receive(old, 24, p.b, 68, true, r));
    CHECK(r.stream.tick(100, r) && r.count == 14);
    CHECK(r.push(101, p) && r.count == 16); // keyboard state survives an unrelated rebind
    CHECK(r.push(102, {}) && r.push(103, p) && r.count == 21);
    CHECK(r.matches(20, 0x19, 21, replacement));
    return 0;
}

static int faults()
{
    Rig r;
    CHECK(r.begin(N803_MOUSE));
    Packet p;
    p.b[6] = 5;
    p.b[23] = 7;
    p.b[46] = 0x7f;
    CHECK(!r.push(1, p) && !r.count && !r.stream.ready());
    p.b[46] = 0;
    CHECK(r.push(2, {}) && r.push(3, p) && r.count == 2);
    CHECK(!r.push(4, p, false) && r.count == 3 && !r.stream.ready());
    CHECK(r.matches(2, 5, 9, keyService) && !r.events[2].b[3]);
    CHECK(r.push(5, {}) && !r.stream.pending());
    r.failAt = 5;
    CHECK(!r.push(6, p) && r.count == 5 && r.stream.pending() == N803_MOUSE);
    CHECK(!r.push(7, p) && r.count == 5);
    CHECK(r.stream.tick(14, r) && r.count == 6 && r.matches(5, 2, 8, padService));
    CHECK(!r.events[5].b[6] && !r.events[5].b[7]); // no wheel replay
    CHECK(r.push(15, p) && r.count == 6); // still waiting for neutral mouse
    CHECK(r.stream.fault(16, r) && r.count == 7 && r.matches(6, 5, 9, keyService));
    CHECK(r.push(17, {}) && r.push(18, p) && r.count == 9);
    p.b[67] = 0x7f;
    CHECK(!r.push(19, p) && r.count == 10 && !r.events[9].b[3]);
    return 0;
}

static Packet contacts(UINT32 mask)
{
    Packet p;
    for (UINT8 i = 0; i < 6; ++i)
        if (mask & (1u << i)) p.finger(p.b[45], i, (UINT16)(i*470), (UINT16)(i*317));
    return p;
}

static int partialDelivery()
{
    // Either step of the three-for-three replacement can fail. Only a
    // neutral retry may follow. The keyboard stays independently available.
    for (unsigned fail = 2; fail <= 3; ++fail) {
        Rig r;
        CHECK(r.begin());
        CHECK(r.push(1, contacts(7)));
        r.failAt = fail;
        CHECK(!r.push(2, contacts(56)) && r.count == fail);
        CHECK(r.stream.pending() == N803_PAD && r.stream.ready() == keyMask);
        CHECK(r.events[1].b[20] == 3 && r.events[1].b[2] == 4);
        Packet packet = contacts(56);
        packet.b[6] = 7;
        CHECK(!r.push(3, packet) && r.count == fail+1);
        CHECK(r.matches(fail, 5, 9, keyService));
        CHECK(!r.stream.tick(9, r) && r.stream.tick(10, r));
        CHECK(r.matches(fail+1, 0x19, 21, padService));
        const auto &neutral = r.events[fail+1];
        CHECK(!neutral.b[1] && neutral.b[20] == (fail == 2 ? 3 : 0));
        for (unsigned i = 0; i < 3; ++i) CHECK(!(neutral.b[2+6*i] & 1));
        CHECK(r.push(11, packet) && r.count == fail+2);
        CHECK(r.push(12, {}) && r.count == fail+3);
        CHECK(r.push(13, contacts(56)) && r.count == fail+4);
        CHECK(r.events[fail+3].b[20] == 3 && r.events[fail+3].b[2] == 7);
    }
    Rig r;
    CHECK(r.stream.bind(keys, keyService, N803_KEYS));
    CHECK(r.push(0, {}) && r.stream.ready() == N803_KEYS);
    Packet tap;
    tap.b[6] = 4;
    tap.b[46] = 5; // explicit key up in the same envelope
    CHECK(r.push(1, tap) && r.count == 2);
    CHECK(r.events[0].b[3] == 4 && !r.events[1].b[3]);
    tap.b[55] = 0x7f;
    CHECK(!r.push(2, tap) && r.count == 2);
    return 0;
}

static int replacements()
{
    // Every pair of zero-to-three-contact sets drawn from six controller IDs.
    for (UINT32 a = 0; a < 64; ++a) {
        if (__builtin_popcount(a) > 3) continue;
        for (UINT32 b = 0; b < 64; ++b) {
            if (__builtin_popcount(b) > 3) continue;
            Rig r;
            CHECK(r.begin());
            CHECK(r.push(1, contacts(a)));
            const unsigned start = r.count;
            CHECK(r.push(2, contacts(b)));
            CHECK(r.count-start == (a == b ? 0u : ((a & ~b) && (b & ~a)) ? 2u : 1u));
            UINT32 active = a, retired = 0;
            for (unsigned j = start; j < r.count; ++j) {
                CHECK(r.matches(j, 0x19, 21, padService));
                const UINT8 *p = r.events[j].b;
                CHECK(p[20] <= 3 && p[3] != p[9] && p[3] != p[15] && p[9] != p[15]);
                UINT32 current = 0, lifted = 0;
                for (UINT32 i = 0; i < p[20]; ++i) {
                    const UINT8 *slot = p+2+6*i;
                    CHECK(slot[1] < 6 && (slot[0] == 4 || slot[0] == 7));
                    CHECK(n803_u16(slot+2) == slot[1]*470 && n803_u16(slot+4) == slot[1]*317);
                    (slot[0] == 4 ? lifted : current) |= 1u << slot[1];
                }
                CHECK((active & ~current) == lifted && !(retired & lifted));
                retired |= lifted;
                active = current;
            }
            CHECK(active == b && retired == (a & ~b));
        }
    }
    return 0;
}

int main()
{
    int rc = descriptors();
    if (!rc) rc = coldAndRelative();
    if (!rc) rc = gaps();
    if (!rc) rc = lifecycle();
    if (!rc) rc = faults();
    if (!rc) rc = partialDelivery();
    if (!rc) rc = replacements();
#if __STDC_HOSTED__
    if (rc) printf("FAIL cover stream line %d\n", rc);
    else printf("PASS generic cover HID and lifecycle, %u assertions\n", checks);
#endif
    return rc ? 1 : 0;
}
