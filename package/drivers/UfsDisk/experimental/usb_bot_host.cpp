/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "UsbBotReadOnly.h"
#if !defined(UFSDISK_HOST_TEST) || !DAGU_MACOS_VERIFIED_ROOT || !DAGU_UFS_READ_ONLY
#error Host-only USB BOT test
#endif
#ifdef _WIN32
#define TEST_API extern "C" __declspec(dllexport)
#else
#define TEST_API extern "C"
#endif
#define CHECK(expr) do { if (!(expr)) return __LINE__; } while (0)
using namespace dagu_ufsdisk;
using namespace dagu_ufsdisk::experimental;

namespace {
enum Fault {
    None, CbwFail, CbwShort, CbwLong, DataFail, DataShort, DataLong, CswFail, CswShort, CswLong,
    Signature, WrongTag, Residue, Failed, PhaseError, Unknown, Removed, Replaced
};
struct Device {
    UINT32 width;
    UINT32 last = 0xfffffffeU;
    UINT32 tag = 0, op = 0, bytes = 0, lba = 0, reads = 0, senses = 0;
    UINT32 transfers = 0, attempts = 0, attention = 0, senseKey = 6;
    BOOL locked = FALSE, valid = TRUE;
    enum { Command, Data, Status } phase = Command;
    Fault fault = None;
    UINT8 *image = nullptr;
};

UINT32 le(const UINT8 *b)
{
    return (UINT32(b[3]) << 24) | (UINT32(b[2]) << 16) | (UINT32(b[1]) << 8) | b[0];
}
VOID big(UINT8 *b, UINT32 v)
{
    for (int i = 3; i >= 0; --i) { b[i] = UINT8(v); v >>= 8; }
}
BOOL claim(VOID *ctx, UINT64 generation)
{
    auto &d = *static_cast<Device *>(ctx);
    if (d.locked || generation != 777) d.valid = FALSE;
    if (d.fault == Removed || !d.valid) return FALSE;
    d.locked = TRUE;
    return TRUE;
}
BOOL release(VOID *ctx, UINT64 generation)
{
    auto &d = *static_cast<Device *>(ctx);
    if (!d.locked || generation != 777) d.valid = FALSE;
    d.locked = FALSE;
    return d.valid && d.fault != Replaced;
}
INT32 outcome(Device &d, UINT32 n, UINT32 *done, Fault base)
{
    ++d.transfers;
    *done = d.fault == base + 1 ? n - 1 : d.fault == base + 2 ? n + 1 : n;
    return d.fault == base ? -1 : 0;
}
INT32 out(VOID *ctx, UINT8 ep, const UINT8 *p, UINT32 size, UINT32 *done)
{
    auto &d = *static_cast<Device *>(ctx);
    if (!d.locked || d.phase != Device::Command || ep != 3 || size != 31 ||
        memcmp(p, "USBC", 4) || le(p + 4) != ++d.tag || p[13]) d.valid = FALSE;
    if (!d.valid) return -1;
    const UINT8 *cdb = p + 15;
    d.op = cdb[0];
    d.bytes = le(p + 8);
    UINT8 expected[16]{};
    expected[0] = UINT8(d.op);
    UINT32 bytes = 0;
    switch (d.op) {
    case 0x00: ++d.attempts; break;
    case 0x03: ++d.senses; bytes = 18; expected[4] = 18; break;
    case 0x25: bytes = 8; break;
    case 0x28: {
        ++d.reads;
        d.lba = (UINT32(cdb[2]) << 24) | (UINT32(cdb[3]) << 16) | (UINT32(cdb[4]) << 8) | cdb[5];
        const UINT32 count = UINT32(cdb[7]) * 256 + cdb[8];
        if (!count || d.lba > d.last || count - 1 > d.last - d.lba) d.valid = FALSE;
        bytes = count * d.width;
        memcpy(expected + 2, cdb + 2, 4);
        memcpy(expected + 7, cdb + 7, 2);
        break;
    }
    default: d.valid = FALSE; // reject all other commands, including writes
    }
    if (memcmp(cdb, expected, 16) || bytes != d.bytes || bytes > 65536 ||
        p[12] != (bytes ? 0x80 : 0) || p[14] != (d.op < 0x20 ? 6 : 10)) d.valid = FALSE;
    if (!d.valid) return -1;
    d.phase = bytes ? Device::Data : Device::Status;
    return outcome(d, size, done, CbwFail);
}
INT32 in(VOID *ctx, UINT8 ep, UINT8 *p, UINT32 size, UINT32 *done)
{
    auto &d = *static_cast<Device *>(ctx);
    if (!d.locked || ep != 0x82 || d.phase == Device::Command ||
        size != (d.phase == Device::Data ? d.bytes : 13)) d.valid = FALSE;
    if (!d.valid) return -1;
    memset(p, 0, size);
    if (d.phase == Device::Data) {
        if (d.op == 0x25) { big(p, d.last); big(p + 4, d.width); }
        if (d.op == 0x03) { p[0] = 0x70; p[2] = UINT8(d.senseKey); p[7] = 10; p[12] = 0x29; }
        if (d.op == 0x28) {
            if (d.image) {
                // Seven MiB of backing at a physical offset of one MiB.
                const UINT64 at = UINT64(d.lba) * d.width;
                if (at < (1U << 20) || at + size > (8U << 20)) { d.valid = FALSE; return -1; }
                memcpy(p, d.image + (at - (1U << 20)), size);
            } else memset(p, 0x5a, size);
        }
        d.phase = Device::Status;
        return outcome(d, size, done, DataFail);
    }
    memcpy(p, "USBS", 4);
    for (int i = 0; i < 4; ++i) p[4 + i] = UINT8(d.tag >> (8 * i));
    if (!d.op && d.attempts <= d.attention) p[12] = 1;
    switch (d.fault) {
    case Signature: p[3] = 'C'; break;
    case WrongTag: p[4] ^= 1; break;
    case Residue: p[8] = 1; break;
    case Failed: p[12] = 1; break;
    case PhaseError: p[12] = 2; break;
    case Unknown: p[12] = 0xff; break;
    default: break;
    }
    d.phase = Device::Command;
    return outcome(d, size, done, CswFail);
}
UsbBotPipes pipes(Device &disk)
{
    return {&disk, 777, 8, 6, 0x50, 0x82, 3, claim, release, out, in};
}

static UINT8 dma[131072], snapshot[131072], output[1 << 20], policy[4096];
static UsbRootReader root512, root4096;
UINT64 copy(VOID *dst, UINT64 offset, const VOID *src, UINT64 length)
{
    if (offset >= sizeof(output) || length > sizeof(output) - offset) return 0;
    memcpy(static_cast<UINT8 *>(dst) + offset, src, length);
    return length;
}

template <UsbRootReader &root>
int run(UINT32 width, const vr_crypto &crypto, UINT8 *image, const UINT8 *key,
        const UINT8 *pins, const UINT8 *ids)
{
    for (int i = 0; i < 6; ++i) {
        Device d{width};
        auto bus = pipes(d);
        if (i == 0) bus.subclass = 5;
        if (i == 1) bus.protocol = 0x62;
        if (i == 2) bus.bulkOut = 0x83;
        if (i == 3) bus.bulkIn = 0x80;
        if (i == 4) bus.interfaceClass = 3;
        if (i == 5) bus.generation = 0;
        UsbBotReadOnly bot;
        CHECK(!bot.probe(bus) && !bot.source().read && !d.transfers);
    }
    for (int i = 0; i < 5; ++i) {
        Device d{width};
        if (i == 0) d.width = 2048;
        if (i == 1) d.last = 0xffffffffU;
        if (i == 2) d.attention = 2;
        if (i == 3) { d.attention = 1; d.senseKey = 2; }
        if (i == 4) d.fault = DataShort;
        UsbBotReadOnly bot;
        CHECK(!bot.probe(pipes(d)) && !bot.source().read && d.valid && !d.locked);
        if (i == 2 || i == 3) CHECK(d.senses == 1 && d.attempts == (i == 2 ? 2U : 1U));
    }
    for (int fault = CbwFail; fault <= Replaced; ++fault) {
        Device d{width};
        UsbBotReadOnly bot;
        CHECK(bot.probe(pipes(d)));
        auto source = bot.source();
        d.fault = static_cast<Fault>(fault);
        d.transfers = 0;
        UINT32 done = 99;
        memset(dma, 0xa5, width);
        CHECK(source.read(source.context, 777, 0, 1, dma, &done) == kUfsStatusIoError && !done);
        for (UINT32 i = 0; i < width; ++i) CHECK(!dma[i]);
        const UINT32 expected = fault == Removed ? 0 : fault <= CbwLong ? 1 : fault <= DataLong ? 2 : 3;
        CHECK(!bot.source().read && !bot.probe(pipes(d)));
        CHECK(source.read(source.context, 777, 0, 1, dma, &done) == kUfsStatusNotReady);
        CHECK(d.transfers == expected && d.valid && !d.locked);
    }

    Device d{width};
    d.attention = 1;
    UsbBotReadOnly bot;
    CHECK(!bot.source().read && bot.probe(pipes(d)));
    CHECK(d.senses == 1 && d.attempts == 2 && d.tag == 4 && !d.locked);
    auto src = bot.source();
    CHECK(src.read && src.sectorBytes == width && src.sectorCount == 0xffffffffU);
    UINT32 done = 17;
    auto read = [&](UINT32 start, UINT32 count) {
        return src.read(src.context, src.generation, start, count, dma, &done);
    };
    CHECK(read(0, 0) && !done);
    CHECK(read(0xfffffffeU, 2) && !done);
    CHECK(read(0xffffffffU, 1) && !done);
    CHECK(read(0, 65536 / width + 1) && !done);
    CHECK(src.read(src.context, 776, 0, 1, dma, &done) && !done && d.tag == 4);
    CHECK(!read(0xfffffffeU, 1) && done == width && d.lba == 0xfffffffeU);
    CHECK(!read(0x01234567, 65536 / width) && done == 65536 && d.lba == 0x01234567);
    CHECK(dma[65535] == 0x5a && d.tag == 6);
    d.image = image;
    CHECK(root.open(src, (1U << 20) / width, (48ULL << 30) / width, crypto, dma, 4096));
    const auto *layout = root.layout();
    CHECK(layout);
    MacRead read4k = usbRootRead4k<root>;
    for (UINT32 i = 0; i < 3; ++i) {
        const auto &extent = layout->root[i];
        vr_view view{};
        CHECK(layout->policy[i].bytes <= sizeof(policy));
        CHECK(!read4k(0, layout->policy[i].first4k, 1, policy));
        CHECK(macOpenPolicy(*layout, i, policy, key, pins + i * 32, ids + i * 16, crypto, view));
        const UfsUserBufferOps ops{output, nullptr, copy};
        UINT64 actual = 0;
        CHECK(!macReadVerified(extent, view, crypto, 0, extent.bytes / 512, ops, actual,
                               read4k, dma, snapshot));
        CHECK(actual == extent.bytes && !memcmp(output, image + ((i + 1) << 20), actual));
    }
    CHECK(d.valid && !d.locked && d.reads == 11);
    d.fault = WrongTag;
    CHECK(read4k(0, layout->root[0].first4k, 1, dma) == kUfsStatusIoError);
    CHECK(!root.layout() && !bot.source().read && !d.locked && d.valid);
    return 0;
}
} // namespace

/* Same in-memory signed fixture ABI as usb_root_host.cpp. */
TEST_API int testUsbRoot(const vr_crypto *crypto, UINT8 *image, const UINT8 *key,
                         const UINT8 *pins, const UINT8 *ids)
{
    const int result = run<root512>(512, *crypto, image, key, pins, ids);
    return result ? result : -run<root4096>(4096, *crypto, image, key, pins, ids);
}
