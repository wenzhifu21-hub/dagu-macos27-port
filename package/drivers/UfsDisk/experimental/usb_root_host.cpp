/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "UsbRootReader.h"
#if !defined(UFSDISK_HOST_TEST) || !DAGU_MACOS_VERIFIED_ROOT || !DAGU_UFS_READ_ONLY
#error Host-only USB root fixture requires read-only verified root
#endif
#ifdef _WIN32
#define TEST_API extern "C" __declspec(dllexport)
#else
#define TEST_API extern "C"
#endif
#define CHECK(expr) do { if (!(expr)) return __LINE__; } while (0)

using namespace dagu_ufsdisk;
using namespace dagu_ufsdisk::experimental;
static constexpr UINT32 kMiB = 1U << 20;
static UINT8 header[4096], dma[131072], snapshot[131072], output[kMiB], policy[4096];
static UsbRootReader usb512, usb4096;

struct FakeDisk {
    UINT8 *image; // only the first seven MiB of the synthetic 48 GiB extent
    UINT64 first;
    UINT32 bytes;
    UINT64 generation = 7;
    UINT32 calls = 0;
    UINT32 faultAt = 0;
    UINT32 fault = 0;
    UINT32 sizes[3]{};
};

static INT32 readSectors(VOID *ctx, UINT64 generation, UINT32 lba, UINT32 count,
                         VOID *out, UINT32 *done)
{
    auto &disk = *static_cast<FakeDisk *>(ctx);
    ++disk.calls;
    if (generation != disk.generation || lba < disk.first || !count ||
        count > 65536 / disk.bytes) return kUfsStatusIoError;
    const UINT64 offset = (lba - disk.first) * disk.bytes;
    const UINT32 size = count * disk.bytes;
    if (offset >= 7 * kMiB || size > 7 * kMiB - offset) return kUfsStatusIoError;
    if (disk.calls <= 3) disk.sizes[disk.calls - 1] = size;
    memcpy(out, disk.image + offset, size);
    *done = size;
    if (disk.faultAt == disk.calls) {
        if (disk.fault == 1) --*done;
        if (disk.fault == 2) ++*done;
        if (disk.fault == 3) return kUfsStatusIoError;
    }
    return kUfsStatusOk;
}

static UINT64 copyOut(VOID *dst, UINT64 offset, const VOID *src, UINT64 length)
{
    if (offset >= kMiB || length > kMiB - offset) return 0;
    memcpy(static_cast<UINT8 *>(dst) + offset, src, length);
    return length;
}

template <UsbRootReader &reader>
static int run(UINT32 bytes, const vr_crypto &crypto, UINT8 *image,
               const UINT8 *key, const UINT8 *pins, const UINT8 *ids)
{
    const UINT64 count = (48ULL << 30) / bytes;
    const UINT64 start = (0xffffffffULL - count) & ~7ULL;
    const UINT64 first = start / (4096 / bytes);
    FakeDisk disk{image, start, bytes};
    const UsbReadSource src{&disk, disk.generation, bytes, start + count, readSectors};
    auto rejected = [&](UsbReadSource source, UINT64 at, UINT64 sectors) {
        UsbRootReader other;
        return !other.open(source, at, sectors, crypto, header, sizeof(header)) && !other.layout();
    };
    CHECK(reader.read4k(0, first, 1, dma) == kUfsStatusNotReady);
    CHECK(rejected(src, 0, count));
    CHECK(rejected(src, start + 1, count));
    CHECK(rejected(src, start, count - 1));
    CHECK(rejected(src, start, ~0ULL));
    CHECK(rejected(src, ~0ULL, count));
    auto bad = src;
    bad.sectorBytes = 2048;
    CHECK(rejected(bad, start, count));
    bad = src;
    bad.sectorCount = 1ULL << 32;
    CHECK(rejected(bad, start, count));
    bad = src;
    bad.generation = 0;
    CHECK(rejected(bad, start, count));
    bad = src;
    bad.read = nullptr;
    CHECK(rejected(bad, start, count));
    if (bytes == 512) CHECK(rejected(src, start - 1, count));
    CHECK(!disk.calls);
    disk.faultAt = 1;
    disk.fault = 1;
    CHECK(rejected(src, start, count) && disk.calls == 1);
    for (UINT8 byte : header) CHECK(!byte);
    image[4095] ^= 1;
    CHECK(rejected(src, start, count));
    image[4095] ^= 1;
    CHECK(reader.open(src, start, count, crypto, header, sizeof(header)));
    CHECK(!reader.open(src, start, count, crypto, header, sizeof(header)));
    CHECK(disk.calls == 3);
    const auto *layout = reader.layout();
    CHECK(layout && layout->imageBytes == 7 * kMiB);
    MacRead read = usbRootRead4k<reader>;
    const UINT64 root = layout->root[0].first4k;
    disk.calls = 0;
    disk.faultAt = 0;
    CHECK(read(0, root, 1, nullptr) == kUfsStatusBadArgument);
    CHECK(read(0, root, 0, dma) == kUfsStatusBadArgument);
    CHECK(read(0, root, 33, dma) == kUfsStatusBadArgument);
    CHECK(read(1, root, 1, dma) == kUfsStatusBadArgument);
    CHECK(read(0, ~0ULL, 1, dma) == kUfsStatusBadArgument);
    CHECK(read(0, first, 1, dma) == kUfsStatusBadArgument);
    CHECK(read(0, root - 1, 2, dma) == kUfsStatusBadArgument);
    CHECK(read(0, root + 34, 2, dma) == kUfsStatusBadArgument);
    CHECK(read(0, layout->policy[2].first4k, 2, dma) == kUfsStatusBadArgument);
    CHECK(read(0, layout->dataFirst4k, 1, dma) == kUfsStatusBadArgument);
    CHECK(read(0, first + UFSDISK_DISK0_BLOCKS_4K, 1, dma) == kUfsStatusBadArgument);
    CHECK(!disk.calls);

    const UfsUserBufferOps ops{output, nullptr, copyOut};
    for (UINT32 i = 0; i < 3; ++i) {
        const auto &extent = layout->root[i];
        const auto &envelope = layout->policy[i];
        CHECK(extent.first4k == first + (1 + i) * 256);
        CHECK(envelope.bytes < sizeof(policy) && extent.bytes < sizeof(output));
        CHECK(!read(0, envelope.first4k, 1, policy));
        for (UINT64 k = envelope.bytes; k < sizeof(policy); ++k) CHECK(policy[k] == 0);
        vr_view view{};
        policy[160] ^= 1;
        CHECK(!macOpenPolicy(*layout, i, policy, key, pins + i * 32, ids + i * 16, crypto, view));
        policy[160] ^= 1;
        CHECK(!macOpenPolicy(*layout, i, policy, key, pins + (i + 1) % 3 * 32, ids + i * 16,
                             crypto, view));
        CHECK(macOpenPolicy(*layout, i, policy, key, pins + i * 32, ids + i * 16, crypto, view));
        UINT64 done = 0;
        auto verified = [&](UINT64 sector, UINT64 sectors) {
            return macReadVerified(extent, view, crypto, sector, sectors, ops, done, read, dma, snapshot);
        };
        UINT8 *data = image + (1 + i) * kMiB;
        const UINT64 sectors = extent.bytes / 512;
        disk.calls = 0;
        CHECK(!verified(0, sectors));
        CHECK(done == extent.bytes && !memcmp(output, data, done));
        if (!i) CHECK(disk.calls == 3 && disk.sizes[0] == 65536 && disk.sizes[1] == 65536 &&
                      disk.sizes[2] == 3 * 4096);
        CHECK(!verified(1, sectors - 1));
        CHECK(done == extent.bytes - 512 && !memcmp(output, data + 512, done));
        CHECK(!verified(sectors - 1, 1));
        CHECK(done == 512 && !memcmp(output, data + extent.bytes - 512, done));
        data[extent.bytes - 1] ^= 1;
        memset(output, 0, 512);
        CHECK(verified(sectors - 1, 1) == kUfsStatusIoError && done == 0);
        for (UINT32 k = 0; k < 512; ++k) CHECK(output[k] == 0);
        data[extent.bytes - 1] ^= 1;
    }

    for (UINT32 fault = 1; fault <= 3; ++fault) {
        UsbRootReader failing;
        CHECK(failing.open(src, start, count, crypto, header, sizeof(header)));
        disk.calls = 0;
        disk.fault = fault;
        disk.faultAt = 2;
        CHECK(failing.read4k(0, root, 32, dma) == kUfsStatusIoError);
        for (UINT8 byte : dma) CHECK(!byte);
        CHECK(!failing.layout() && failing.read4k(0, root, 1, dma) == kUfsStatusNotReady);
        CHECK(disk.calls == 2 && !failing.open(src, start, count, crypto, header, sizeof(header)));
    }
    ++disk.generation;
    CHECK(read(0, root, 1, dma) == kUfsStatusIoError);
    CHECK(!reader.layout() && read(0, root, 1, dma) == kUfsStatusNotReady);
    return 0;
}

TEST_API int testUsbRoot(const vr_crypto *crypto, UINT8 *image, const UINT8 *key,
                         const UINT8 *pins, const UINT8 *ids)
{
    const int result = run<usb512>(512, *crypto, image, key, pins, ids);
    return result ? result : -run<usb4096>(4096, *crypto, image, key, pins, ids);
}
