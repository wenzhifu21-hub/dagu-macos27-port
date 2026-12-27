/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Experimental, unconnected transport for the macOS verified-root path. */
#pragma once
#include "UfsMacWindows.h"

namespace dagu_ufsdisk::experimental {

/* The backend owns DMA and serialization. It must reject stale media before
 * and after each transfer, and return a stable CPU copy (not device-owned DMA).
 * A successful read reports the exact number of bytes copied. No write hook. */
struct UsbReadSource {
    VOID *context;
    UINT64 generation;
    UINT32 sectorBytes;
    UINT64 sectorCount;
    INT32 (*read)(VOID *context, UINT64 generation, UINT32 sector, UINT32 count,
                  VOID *out, UINT32 *bytesDone);
};

class UsbRootReader {
public:
    constexpr UsbRootReader() = default;
    UsbRootReader(const UsbRootReader &) = delete;
    UsbRootReader &operator=(const UsbRootReader &) = delete;

    /* Open once, before publication, with an independently selected external
     * extent. No partition search, fallback disk or persistent Data backend.
     * Header and MacLayout are untrusted until all three policies are opened. */
    BOOL open(const UsbReadSource &source, UINT64 firstSector, UINT64 sectors,
              const vr_crypto &crypto, UINT8 *header, UINTN headerBytes)
    {
        if (attempted_) return FALSE;
        attempted_ = TRUE;
        if (!source.read || !source.context || !source.generation ||
            (source.sectorBytes != 512 && source.sectorBytes != 4096) ||
            !source.sectorCount || source.sectorCount > 0xffffffffULL ||
            !firstSector || firstSector >= source.sectorCount ||
            sectors > source.sectorCount - firstSector ||
            !header || headerBytes != 4096 || !crypto.sha256) return FALSE;
        const UINT32 ratio = 4096U / source.sectorBytes;
        if (firstSector % ratio || sectors != UFSDISK_UNIXNU_TOTAL_BLOCKS_4K * ratio)
            return FALSE;

        source_ = source;
        UnixnuDiskGeometry geom{};
        geom.valid = TRUE;
        geom.unixnuFirst4k = firstSector / ratio;
        geom.unixnuBlocks4k = UFSDISK_UNIXNU_TOTAL_BLOCKS_4K;
        geom.logReserveFirst4k = geom.unixnuFirst4k + UFSDISK_DISK0_BLOCKS_4K;
        geom.logReserveBlocks4k = UFSDISK_LOGRESERVE_BLOCKS_4K;
        if (!transfer(geom.unixnuFirst4k, 1, header) ||
            !macParseLayout(header, headerBytes, geom, crypto, layout_)) {
            memset(header, 0, headerBytes);
            return FALSE;
        }
        __atomic_store_n(&online_, 1U, __ATOMIC_RELEASE);
        return TRUE;
    }

    const MacLayout *layout() const
    {
        return __atomic_load_n(&online_, __ATOMIC_ACQUIRE) ? &layout_ : nullptr;
    }

    /* For policy staging and macReadVerified only. The caller owns a buffer
     * of at least blocks * 4096 bytes. Never return raw bytes to userspace. */
    INT32 read4k(UINT8 lun, UINT64 first, UINT32 blocks, VOID *out)
    {
        if (!layout()) return kUfsStatusNotReady;
        if (lun || !blocks || blocks > UFSDISK_DMA_BUF_BYTES / 4096 || !out)
            return kUfsStatusBadArgument;

        for (unsigned i = 0; i < 6; ++i) {
            const MacExtent &part = i < 3 ? layout_.root[i] : layout_.policy[i - 3];
            const UINT64 length = macBlocks(part.bytes);
            if (first < part.first4k || first - part.first4k >= length) continue;
            const UINT64 at = first - part.first4k;
            if (blocks > length - at) return kUfsStatusBadArgument;
            auto *bytes = static_cast<UINT8 *>(out);
            if (!transfer(first, blocks, bytes) || !layout()) {
                __atomic_store_n(&online_, 0U, __ATOMIC_RELEASE);
                memset(bytes, 0, blocks * 4096U);
                return kUfsStatusIoError;
            }
            if (at + blocks == length && part.bytes % 4096) {
                const UINT32 pad = static_cast<UINT32>(4096 - part.bytes % 4096);
                memset(bytes + blocks * 4096U - pad, 0, pad);
            }
            return kUfsStatusOk;
        }
        return kUfsStatusBadArgument;
    }

private:
    /* The capacity bound in open also excludes READ CAPACITY(10)'s overflow
     * marker. All calls are constrained to the header or one parsed extent. */
    BOOL transfer(UINT64 first, UINT32 blocks, UINT8 *out) const
    {
        const UINT32 ratio = 4096U / source_.sectorBytes;
        while (blocks) {
            const UINT32 n = blocks > 16 ? 16 : blocks; // at most 64 KiB
            const UINT64 sector = first * ratio;
            const UINT32 count = n * ratio;
            UINT32 done = 0;
            if (sector >= source_.sectorCount || count > source_.sectorCount - sector ||
                source_.read(source_.context, source_.generation, static_cast<UINT32>(sector),
                             count, out, &done) != kUfsStatusOk || done != n * 4096U)
                return FALSE;
            out += n * 4096U;
            first += n;
            blocks -= n;
        }
        return TRUE;
    }

    UsbReadSource source_{};
    MacLayout layout_{};
    BOOL attempted_ = FALSE;
    UINT32 online_ = 0;
};

/* MacRead has no context argument. Bind to one kernel-lifetime reader. */
template <UsbRootReader &Reader>
inline INT32 usbRootRead4k(UINT8 lun, UINT64 first, UINT32 blocks, VOID *out)
{
    return Reader.read4k(lun, first, blocks, out);
}
} // namespace dagu_ufsdisk::experimental
