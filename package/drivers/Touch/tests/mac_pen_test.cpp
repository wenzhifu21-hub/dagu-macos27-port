// SPDX-License-Identifier: BSD-2-Clause-Patent
// Synthetic HID only. No pen identifiers, firmware writes or device access.
#include "../DaguMacPen.h"
#if __STDC_HOSTED__
#include <stdio.h>
#define CHECK(x) do { if (!(x)) { printf("FAIL line %d: %s\n", __LINE__, #x); return 1; } } while (0)
#else
#define CHECK(x) do { if (!(x)) return __LINE__; } while (0)
#endif

static UINT64 lastService;
static UINT32 calls, errors;
static UINT8 last[kDaguPenBytes];
static bool fail;

static INT32 sendReport(UINT64 service, const UINT8 *data, UINT32 length)
{
    ++calls;
    lastService = service;
    if (!service || !dagu_pen_report_valid(data, length)) {
        ++errors;
        return -2;
    }
    for (UINT32 i = 0; i < length; ++i) last[i] = data[i];
    return fail ? -1 : 0;
}

static int checkDescriptor()
{
    // Decode the short HID items that determine the input report layout.
    UINT32 size = 0, count = 0, bits = 0, depth = 0, report = 0, inputs = 0;
    constexpr UINT32 widths[] = {4, 4, 8, 32, 16, 16};
    const auto &d = kDaguPenDescriptor;
    for (UINT32 i = 0; i < sizeof d;) {
        const UINT8 key = d[i++];
        UINT32 length = key & 3u;
        if (length == 3) length = 4;
        CHECK(key != 0xfe && i + length <= sizeof d);
        UINT32 val = 0;
        for (UINT32 j = 0; j < length; ++j) val |= (UINT32)d[i++] << (8 * j);
        switch (key) {
        case 0xa1: ++depth; break;
        case 0xc0: CHECK(depth); --depth; break;
        case 0x85: CHECK(!report && val == 5); report = val; break;
        case 0x75: size = val; break;
        case 0x95: count = val; break;
        case 0x81:
            CHECK(depth == 2 && report == 5 && inputs < 6 && size * count == widths[inputs]);
            CHECK(val == (inputs == 1 ? 3u : 2u));
            bits += size * count;
            ++inputs;
            break;
        }
    }
    CHECK(!depth && inputs == 6 && bits == (kDaguPenBytes - 1) * 8);
    return 0;
}

int main()
{
    CHECK(!checkDescriptor());
    UINT8 data[kDaguPenBytes] = {};
    HxPenSample down = {HX_PEN_CONTACT, 12799, 20479, 0, -60, 60, 0};
    for (UINT16 p = 0; p < 4096; ++p) {
        for (UINT8 buttons = 0; buttons < 4; ++buttons) {
            down.pressure = p;
            down.buttons = buttons;
            CHECK(dagu_pen_pack(down, false, data) && dagu_pen_report_valid(data, sizeof data));
            CHECK(data[0] == 5 && data[1] == 3 + buttons * 4 && data[2] == 1);
            CHECK(data[3] == 255 && data[4] == 127 && data[5] == 255 && data[6] == 127);
            CHECK((data[7] | (data[8] << 8)) == p && data[9] == 196 && data[10] == 60);
            CHECK(dagu_pen_pack(down, true, data) && dagu_pen_report_valid(data, sizeof data));
            CHECK(!data[1] && data[3] == 255 && data[6] == 127);
            for (UINT32 i = 7; i < 11; ++i) CHECK(!data[i]);
        }
    }
    for (UINT32 byte = 0; byte < 256; ++byte) {
        CHECK(dagu_pen_pack(down, false, data));
        data[1] = (UINT8)byte;
        CHECK(dagu_pen_report_valid(data, sizeof data) ==
              (byte == 3 || byte == 7 || byte == 11 || byte == 15));
        data[1] = 3;
        data[9] = (UINT8)byte;
        CHECK(dagu_pen_report_valid(data, sizeof data) == (byte <= 60 || byte >= 196));
    }
    CHECK(!dagu_pen_report_valid(nullptr, sizeof data));
    CHECK(!dagu_pen_report_valid(data, sizeof data - 1));
    HxPenSample bad = down;
    bad.pressure = 4096;
    CHECK(!dagu_pen_pack(bad, false, data));
    bad = down;
    bad.buttons = 4;
    CHECK(!dagu_pen_pack(bad, false, data));
    bad = down;
    bad.x = 12800;
    CHECK(!dagu_pen_pack(bad, false, data));
    bad = down;
    bad.tiltY = 61;
    CHECK(!dagu_pen_pack(bad, false, data));

    constexpr UINT64 a = 0x100000012ULL, b = 0x200000012ULL;
    const HxPenSample hover = {HX_PEN_HOVER, 111, 222, 0, 0, 0, 0};
    const HxPenSample leave = {HX_PEN_LEAVE, 0, 0, 0, 0, 0, 0};
    const HxPenSample invalid = {};
    DaguPenStream stream;
    stream.sample(1, a, hover, sendReport);
    stream.sample(2, a, leave, sendReport);
    CHECK(!calls && !stream.active());
    fail = true;
    stream.sample(3, a, down, sendReport);
    CHECK(calls == 1 && !stream.active());
    fail = false;
    stream.sample(4, a, down, sendReport);
    CHECK(calls == 2 && stream.active() && stream.owner() == a && last[1] == 15);
    stream.sample(5, a, down, sendReport);
    stream.tick(10000, a, sendReport);
    CHECK(calls == 2 && !stream.armed());
    down.pressure = 5;
    stream.sample(10001, a, down, sendReport);
    CHECK(calls == 3 && last[7] == 5 && !last[8]);
    down.buttons = 1;
    stream.sample(10002, a, down, sendReport);
    CHECK(calls == 4 && last[1] == 7);
    stream.sample(10003, a, invalid, sendReport);
    CHECK(stream.armed() && !stream.pending());
    stream.sample(10004, a, down, sendReport);
    CHECK(!stream.armed() && calls == 4);
    fail = true;
    stream.sample(10005, a, hover, sendReport);
    CHECK(stream.pending() && calls == 5 && !last[1] && last[3] == 255);
    stream.tick(10012, a, sendReport);
    CHECK(calls == 5);
    stream.sample(10012, a, down, sendReport);
    CHECK(calls == 5);
    fail = false;
    stream.tick(10013, a, sendReport);
    CHECK(calls == 6 && !last[1] && !stream.active());
    stream.sample(10014, a, down, sendReport);
    CHECK(calls == 6);
    stream.sample(10015, a, leave, sendReport);
    stream.sample(10016, a, down, sendReport);
    CHECK(calls == 7 && lastService == a);
    stream.sample(10017, b, down, sendReport);
    CHECK(calls == 7 && !stream.active());
    stream.sample(10018, b, hover, sendReport);
    stream.sample(10019, b, down, sendReport);
    CHECK(calls == 8 && lastService == b);
    stream.fault(10020, false);
    stream.fault(10050, false);
    stream.tick(10083, b, sendReport);
    CHECK(calls == 8);
    stream.tick(10084, b, sendReport);
    CHECK(calls == 9 && !last[1] && !stream.active());
    stream.sample(10085, b, down, sendReport);
    CHECK(calls == 9);
    stream.sample(10086, b, hover, sendReport);
    stream.sample(10087, b, down, sendReport);
    stream.fault(10088, true);
    stream.tick(10088, b, sendReport);
    CHECK(calls == 11 && !last[1] && !stream.armed());
    CHECK(!errors);
#if __STDC_HOSTED__
    printf("PASS: pen descriptor, 16384 pressure/button pairs, rematch and independent lift recovery\n");
#endif
    return 0;
}
