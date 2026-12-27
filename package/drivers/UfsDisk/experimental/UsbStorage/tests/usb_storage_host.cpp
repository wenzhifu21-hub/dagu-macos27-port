/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "../UsbStorage.h"
#ifndef UFSDISK_HOST_TEST
#error Host fixture only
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
static constexpr UINT32 MiB = 1U << 20;
static UsbGptWorkspace ws;
static UsbStorage root512, root4096;
static UINT8 dma[UFSDISK_DMA_BUF_BYTES], snapshot[UFSDISK_DMA_BUF_BYTES], output[MiB], policy[3][4096];

static HsBotDevice device()
{
    return {51, TRUE, TRUE, 1,
            {18, 1, 0, 2, 0, 0, 0, 64, 0x34, 0x12, 0x78, 0x56, 0, 1, 1, 2, 3, 1},
            {9, 2, 32, 0, 1, 1, 0, 0x80, 250,
             9, 4, 0, 0, 2, 8, 6, 0x50, 0,
             7, 5, 0x82, 2, 0, 2, 0, 7, 5, 3, 2, 0, 2, 0},
            18, 32};
}

static VOID put64(UINT8 *p, UINT64 value)
{
    ufsStoreLe32(p, UINT32(value));
    ufsStoreLe32(p + 4, UINT32(value >> 32));
}
static VOID putBig(UINT8 *p, UINT32 value)
{
    for (int i = 3; i >= 0; --i) { p[i] = UINT8(value); value >>= 8; }
}
static VOID headerCrc(UINT8 *h)
{
    ufsStoreLe32(h + 16, 0);
    ufsStoreLe32(h + 16, ufsCrc32(h, 92));
}

/* The only populated regions are PMBR, GPT headers/tables and the 7 MiB
 * fixture provided by test_usb_root.py. Any broader scan fails the test. */
struct Medium {
    UsbDiskPin pin;
    UINT8 mbr[4096], hdr[4096], backup[4096], table[16384], mirror[16384];
    UINT8 *image;
    UINT32 reads, commands, badRead, last, first, n;
    BOOL shortRead, invalid, locked, replaced;
    UINT32 tag, lba, bytes;
    enum { Idle, Ready, Capacity, Read, Status } phase;
};

static Medium disk;
static VOID seal(Medium &d)
{
    memcpy(d.mirror, d.table, sizeof(d.table));
    ufsStoreLe32(d.hdr + 88, ufsCrc32(d.table, sizeof(d.table)));
    headerCrc(d.hdr);
    memcpy(d.backup, d.hdr, sizeof(d.hdr));
    put64(d.backup + 24, d.last);
    put64(d.backup + 32, 1);
    put64(d.backup + 72, d.last - d.n);
    headerCrc(d.backup);
}
static VOID reset(Medium &d, UINT32 width, UINT8 *image)
{
    memset(&d, 0, sizeof(d));
    d.pin = {0x1234, 0x5678, width, 0xffffffffULL, {1, 9}, {2, 8}, {3, 7}};
    d.image = image;
    d.first = MiB / width;
    d.last = UINT32(d.pin.sectorCount - 1);
    d.n = sizeof(d.table) / width;
    d.mbr[510] = 0x55;
    d.mbr[511] = 0xaa;
    d.mbr[450] = 0xee;
    ufsStoreLe32(d.mbr + 454, 1);
    ufsStoreLe32(d.mbr + 458, d.last);
    memcpy(d.hdr, "EFI PART", 8);
    ufsStoreLe32(d.hdr + 8, 0x10000);
    ufsStoreLe32(d.hdr + 12, 92);
    put64(d.hdr + 24, 1);
    put64(d.hdr + 32, d.last);
    put64(d.hdr + 40, 2 + d.n);
    put64(d.hdr + 48, d.last - d.n - 1);
    memcpy(d.hdr + 56, d.pin.diskGuid, 16);
    put64(d.hdr + 72, 2);
    ufsStoreLe32(d.hdr + 80, 128);
    ufsStoreLe32(d.hdr + 84, 128);
    // Unrelated non-overlapping partition before the target.
    d.table[0] = 4;
    d.table[16] = 5;
    put64(d.table + 32, 2 + d.n);
    put64(d.table + 40, d.first - 1);
    UINT8 *entry = d.table + 127 * 128;
    memcpy(entry, d.pin.typeGuid, 16);
    memcpy(entry + 16, d.pin.partitionGuid, 16);
    put64(entry + 32, d.first);
    put64(entry + 40, d.first + (48ULL << 30) / width - 1);
    seal(d);
}

static INT32 sectorRead(VOID *ctx, UINT64 gen, UINT32 lba, UINT32 count, VOID *buf, UINT32 *done)
{
    Medium &d = *static_cast<Medium *>(ctx);
    const UINT32 width = d.pin.sectorBytes;
    const UINT64 offset = UINT64(lba) * width;
    ++d.reads;
    *done = 0;
    if (d.reads == d.badRead && !d.shortRead) return -1;
    const UINT8 *src = nullptr;
    if (lba == 0 && count == 1) src = d.mbr;
    if (lba == 1 && count == 1) src = d.hdr;
    if (lba == d.last && count == 1) src = d.backup;
    if (lba == 2 && count == d.n) src = d.table;
    if (lba == d.last - d.n && count == d.n) src = d.mirror;
    if (offset >= MiB && offset + UINT64(count) * width <= 8 * MiB) src = d.image + offset - MiB;
    if (!src || gen != 51 || !count || count > 65536 / width) { d.invalid = TRUE; return -1; }
    *done = count * width - (d.reads == d.badRead ? 1 : 0);
    memcpy(buf, src, *done);
    return 0;
}
static BOOL acquire(VOID *ctx, UINT64 gen)
{
    auto &d = *static_cast<Medium *>(ctx);
    if (d.locked || gen != 51 || d.replaced) return FALSE;
    d.locked = TRUE;
    return TRUE;
}
static BOOL release(VOID *ctx, UINT64 gen)
{
    auto &d = *static_cast<Medium *>(ctx);
    const BOOL ok = d.locked && gen == 51 && !d.replaced;
    d.locked = FALSE;
    return ok;
}
static INT32 send(VOID *ctx, UINT8 ep, const UINT8 *cbw, UINT32 len, UINT32 *done)
{
    auto &d = *static_cast<Medium *>(ctx);
    ++d.commands;
    if (!d.locked || d.phase != Medium::Idle || ep != 3 || len != 31 ||
        memcmp(cbw, "USBC", 4) || cbw[13] || ufsLoadLe32(cbw + 4) != ++d.tag) {
        d.invalid = TRUE;
        return -1;
    }
    d.bytes = ufsLoadLe32(cbw + 8);
    const UINT8 *c = cbw + 15;
    if (c[0] == 0 && !cbw[12] && !d.bytes) d.phase = Medium::Ready;
    else if (c[0] == 0x25 && cbw[12] == 0x80 && d.bytes == 8) d.phase = Medium::Capacity;
    else if (c[0] == 0x28 && cbw[12] == 0x80 && d.bytes == ((UINT32(c[7]) << 8) | c[8]) * d.pin.sectorBytes) {
        d.phase = Medium::Read;
        d.lba = (UINT32(c[2]) << 24) | (UINT32(c[3]) << 16) | (UINT32(c[4]) << 8) | c[5];
    } else { d.invalid = TRUE; return -1; }
    *done = len;
    return 0;
}
static INT32 receive(VOID *ctx, UINT8 ep, UINT8 *p, UINT32 len, UINT32 *done)
{
    auto &d = *static_cast<Medium *>(ctx);
    if (!d.locked || ep != 0x82) { d.invalid = TRUE; return -1; }
    *done = len;
    if (d.phase == Medium::Read && len == d.bytes) {
        d.phase = Medium::Status;
        return sectorRead(ctx, 51, d.lba, len / d.pin.sectorBytes, p, done);
    }
    if (d.phase == Medium::Capacity && len == 8) {
        putBig(p, d.last);
        putBig(p + 4, d.pin.sectorBytes);
        d.phase = Medium::Status;
        return 0;
    }
    if ((d.phase == Medium::Ready || d.phase == Medium::Status) && len == 13) {
        memset(p, 0, 13);
        memcpy(p, "USBS", 4);
        ufsStoreLe32(p + 4, d.tag);
        d.phase = Medium::Idle;
        return 0;
    }
    d.invalid = TRUE;
    return -1;
}
static UsbBotPipes pipes(Medium &d)
{
    return {&d, 51, 8, 6, 0x50, 0x82, 3, acquire, release, send, receive};
}
static UINT64 copy(VOID *dst, UINT64 offset, const VOID *src, UINT64 len)
{
    if (offset > sizeof(output) || len > sizeof(output) - offset) return 0;
    memcpy(static_cast<UINT8 *>(dst) + offset, src, len);
    return len;
}

template <UsbStorage &root>
int run(UINT32 width, const vr_crypto &crypto, UINT8 *image,
        const UINT8 *key, const UINT8 *pins, const UINT8 *ids)
{
    auto &d = disk;
    reset(d, width, image);
    const auto pin = d.pin;
    const auto bus = pipes(d);
    CHECK(validateHsBot(device(), pin, bus));
    HsBotDevice reversed = device();
    memcpy(reversed.config + 18, device().config + 25, 7);
    memcpy(reversed.config + 25, device().config + 18, 7);
    CHECK(validateHsBot(reversed, pin, bus));
    for (UINT32 i = 0; i < 22; ++i) {
        auto dev = device();
        switch (i) {
        case 0: dev.highSpeed = FALSE; break;
        case 1: dev.deviceBytes--; break;
        case 2: dev.configBytes++; break;
        case 3: dev.generation++; break;
        case 4: dev.activeConfiguration++; break;
        case 5: dev.device[8]++; break;
        case 6: dev.device[10]++; break;
        case 7: dev.device[17]++; break;
        case 8: dev.config[2]++; break;
        case 9: dev.config[4]++; break;
        case 10: dev.config[7] = 0; break;
        case 11: dev.config[12]++; break;
        case 12: dev.config[13]--; break;
        case 13: dev.config[14] = 3; break;
        case 14: dev.config[16] = 0x62; break;
        case 15: dev.config[20] = 0x80; break;
        case 16: dev.config[21] = 3; break;
        case 17: dev.config[22]++; break;
        case 18: dev.config[27] = 0x83; break;
        case 19: dev.config[27] = 0x43; break;
        case 20: dev.config[27] = 4; break;
        case 21: dev.directAttached = FALSE; break;
        }
        UsbStorage bad;
        CHECK(bad.openUsbRoot(dev, pin, bus, crypto, ws) == UsbProbe::Descriptor);
        CHECK(!bad.candidateLayout() && !d.commands);
    }
    d.replaced = TRUE;
    UsbStorage gone;
    CHECK(gone.openUsbRoot(device(), pin, bus, crypto, ws) == UsbProbe::Transport);
    CHECK(!d.commands && !d.locked && !gone.candidateLayout());
    for (UINT32 i = 0; i < 25; ++i) {
        reset(d, width, image);
        auto expected = pin;
        UINT8 *e = d.table + 127 * 128;
        switch (i) {
        case 0: d.mbr[511] = 0; break;
        case 1: d.mbr[462]++; break;
        case 2: d.mbr[458]--; break;
        case 3: d.hdr[16]++; break;
        case 4: put64(d.hdr + 72, d.first); seal(d); break;
        case 5: put64(d.hdr + 48, d.last - d.n); seal(d); break;
        case 6: put64(d.hdr + 40, 2); seal(d); break;
        case 7: d.backup[16]++; break;
        case 8: d.backup[56]++; headerCrc(d.backup); break;
        case 9: d.table[56]++; break;
        case 10: d.mirror[56]++; break;
        case 11: e[16]++; seal(d); break;
        case 12: e[0]++; seal(d); break;
        case 13: e[40]--; seal(d); break;
        case 14: put64(e + 40, ~0ULL); seal(d); break;
        case 15: put64(d.table + 40, d.first); seal(d); break;
        case 16: memcpy(d.table + 16, e + 16, 16); seal(d); break;
        case 17: expected.diskGuid[8]++; break;
        case 18: expected.sectorCount--; break;
        case 19: expected.sectorBytes = width == 512 ? 4096 : 512; break;
        case 20: put64(d.backup + 72, 2); headerCrc(d.backup); break;
        case 21: d.hdr[92]++; seal(d); break;
        case 22: d.table[128 + 56]++; seal(d); break;
        case 23: put64(e + 32, 0x100000000ULL); seal(d); break;
        case 24: put64(d.hdr + 32, d.last - 1); seal(d); break;
        }
        UsbStorage bad;
        CHECK(bad.openUsbRoot(device(), expected, bus, crypto, ws) == UsbProbe::Partition);
        CHECK(!bad.candidateLayout() && !d.invalid && !d.locked && d.reads <= 5);
        CHECK(bad.openUsbRoot(device(), pin, bus, crypto, ws) == UsbProbe::AlreadyAttempted);
    }
    for (UINT32 i = 1; i <= 12; ++i) {
        reset(d, width, image);
        d.badRead = (i + 1) / 2;
        d.shortRead = i % 2 == 0;
        UsbStorage bad;
        CHECK(bad.openUsbRoot(device(), pin, bus, crypto, ws) ==
              (d.badRead == 6 ? UsbProbe::Directory : UsbProbe::Partition));
        CHECK(!bad.candidateLayout() && !d.invalid && !d.locked && d.reads == d.badRead);
    }
    reset(d, width, image);
    UsbStorage wrongHeader;
    image[4095] ^= 1;
    CHECK(wrongHeader.openUsbRoot(device(), pin, bus, crypto, ws) == UsbProbe::Directory);
    image[4095] ^= 1;
    CHECK(!wrongHeader.candidateLayout() && d.reads == 6);
    reset(d, width, image);
    CHECK(root.openUsbRoot(device(), pin, bus, crypto, ws) == UsbProbe::Candidate);
    CHECK(d.reads == 6 && !d.invalid && !d.locked);
    CHECK(usb_gpt::zeros(reinterpret_cast<const UINT8 *>(&ws), sizeof(ws)));
    MacRead read4k = usbStorageRead4k<root>;
    const MacLayout *layout = root.candidateLayout();
    CHECK(layout && !read4k(0, layout->policy[0].first4k, 1, policy[0]));
    CHECK(read4k(0, layout->dataFirst4k, 1, dma) == kUfsStatusBadArgument);
    vr_view views[3]{};
    for (unsigned i = 0; i < 3; ++i) {
        CHECK(layout->policy[i].bytes <= sizeof(policy[i]));
        if (i) CHECK(!read4k(0, layout->policy[i].first4k, 1, policy[i]));
        CHECK(macOpenPolicy(*layout, i, policy[i], key, pins + i * 32, ids + i * 16, crypto, views[i]));
    }
    for (unsigned i = 0; i < 3; ++i) {
        const MacExtent &extent = layout->root[i];
        UINT64 done = 0;
        const UfsUserBufferOps ops{output, nullptr, copy};
        CHECK(!macReadVerified(extent, views[i], crypto, 0, extent.bytes / 512,
                               ops, done, read4k, dma, snapshot));
        CHECK(done == extent.bytes && !memcmp(output, image + (i + 1) * MiB, done));
    }
    CHECK(!d.invalid && !d.locked && d.reads == 14);
    d.replaced = TRUE;
    memset(dma, 0xa5, 4096);
    CHECK(read4k(0, layout->root[0].first4k, 1, dma) == kUfsStatusIoError);
    CHECK(!root.candidateLayout() && !d.locked && usb_gpt::zeros(dma, 4096));
    CHECK(root.openUsbRoot(device(), pin, bus, crypto, ws) == UsbProbe::AlreadyAttempted);
    return 0;
}
} // namespace

TEST_API int testUsbRoot(const vr_crypto *crypto, UINT8 *image, const UINT8 *key,
                         const UINT8 *pins, const UINT8 *ids)
{
    const int result = run<root512>(512, *crypto, image, key, pins, ids);
    return result ? result : -run<root4096>(4096, *crypto, image, key, pins, ids);
}
