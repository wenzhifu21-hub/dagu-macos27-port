/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* macOS 26C5035r only. Six untrusted SHNGROOT v2 extents on dedicated unixnu.
 * The digest of this directory detects damage. Only vr_open authenticates a policy. */
#pragma once
#include "UfsGptLayout.h"
#include "UfsEngineContract.h"
#include "verified_root.h"
#include <string.h>

namespace dagu_ufsdisk {
struct MacExtent {
    UINT64 first4k, bytes;
    UINT8 sha256[32];
};
struct MacLayout {
    MacExtent root[3], policy[3];
    UINT64 imageBytes, dataFirst4k, dataBlocks4k;
};

#ifndef DAGU_MACOS_DATA_GIB
#define DAGU_MACOS_DATA_GIB 16
#endif
static_assert(DAGU_MACOS_DATA_GIB >= 3 && DAGU_MACOS_DATA_GIB < 47);
constexpr UINT64 kMacDataPages = UINT64(DAGU_MACOS_DATA_GIB) << 18;
/* UniXNU/drivers/RamBlock/PersistOverlay.h: one header page, bitmap, page contents. */
constexpr UINT64 kMacDataBlocks = 1 + (kMacDataPages + 32767) / 32768 + kMacDataPages;
constexpr UINT64 kMacAlignment = 1ULL << 20;
constexpr UINT64 kMacSignedBytes = VR_HEADER_BYTES + VR_SIGNATURE_BYTES;
constexpr UINT64 macBlocks(UINT64 bytes) { return bytes / 4096 + (bytes % 4096 != 0); }

inline BOOL macParseLayout(const UINT8 *header, UINTN length, const UnixnuDiskGeometry &geom,
                           const vr_crypto &crypto, MacLayout &out)
{
    out = {};
    if (!header || length != 4096 || !crypto.sha256 || !geom.valid ||
        geom.unixnuFirst4k > 0xffffffffULL || !geom.unixnuFirst4k ||
        geom.unixnuBlocks4k != UFSDISK_UNIXNU_TOTAL_BLOCKS_4K ||
        geom.unixnuBlocks4k > 0x100000000ULL - geom.unixnuFirst4k ||
        geom.unixnuBlocks4k <= UFSDISK_LOGRESERVE_BLOCKS_4K + kMacDataBlocks + 1024 ||
        geom.logReserveBlocks4k != UFSDISK_LOGRESERVE_BLOCKS_4K ||
        geom.logReserveFirst4k != geom.unixnuFirst4k + geom.unixnuBlocks4k - geom.logReserveBlocks4k ||
        memcmp(header, "SHNGROOT", 8) || ufsLoadLe32(header + 8) != 2 ||
        ufsLoadLe32(header + 12) != 6) return FALSE;
    UINT8 digest[32];
    if (!crypto.sha256(header, 4064, digest) || memcmp(digest, header + 4064, 32)) return FALSE;
    MacLayout plan{};
    plan.dataBlocks4k = kMacDataBlocks;
    plan.dataFirst4k = geom.logReserveFirst4k - kMacDataBlocks;
    plan.imageBytes = ufsLoadLe64(header + 16);
    if (plan.imageBytes % kMacAlignment ||
        plan.imageBytes / 4096 > plan.dataFirst4k - geom.unixnuFirst4k - 1024) return FALSE;
    const CHAR8 *names[] = {"OS", "SystemOS", "App", "OS.vroot", "SystemOS.vroot", "App.vroot"};
    UINT64 next = kMacAlignment;
    for (unsigned i = 0; i < 6; ++i) {
        const UINT8 *entry = header + 24 + i * 128;
        const UINTN n = strlen(names[i]);
        if (memcmp(entry, names[i], n)) return FALSE;
        for (UINTN j = n; j < 32; ++j) if (entry[j]) return FALSE;
        for (UINTN j = 88; j < 128; ++j) if (entry[j]) return FALSE;
        const UINT64 size = ufsLoadLe64(entry + 40);
        if (ufsLoadLe64(entry + 32) != next || !size || next >= plan.imageBytes ||
            size > plan.imageBytes - next || ufsLoadLe32(entry + 48) != (i < 3 ? 512U : 4096U) ||
            ufsLoadLe32(entry + 52) != (i < 3 ? 1U : 3U)) return FALSE;
        if (i < 3 ? (size % 512 != 0) :
            (size != kMacSignedBytes + macBlocks(plan.root[i - 3].bytes) * 32 ||
             size > (160ULL << 20))) return FALSE;
        MacExtent &part = i < 3 ? plan.root[i] : plan.policy[i - 3];
        part.first4k = geom.unixnuFirst4k + next / 4096;
        part.bytes = size;
        memcpy(part.sha256, entry + 56, 32);
        next += (size + kMacAlignment - 1) & ~(kMacAlignment - 1);
    }
    for (UINTN i = 24 + 6 * 128; i < 4064; ++i) if (header[i]) return FALSE;
    if (next != plan.imageBytes) return FALSE;
    out = plan;
    return TRUE;
}

inline BOOL macOpenPolicy(const MacLayout &plan, unsigned i, const UINT8 *envelope,
                          const UINT8 *key, const UINT8 *pin, const UINT8 *uuid,
                          const vr_crypto &crypto, vr_view &out)
{
    out = {};
    vr_view view{};
    UINT8 digest[32];
    if (i >= 3 || !envelope || !key || !pin || !uuid || !crypto.sha256 ||
        !crypto.sha256(envelope, plan.policy[i].bytes, digest) ||
        memcmp(digest, plan.policy[i].sha256, 32) ||
        vr_open(envelope, plan.policy[i].bytes, key, 1, &crypto, &view) != VR_OK ||
        !view.hashes || view.image_bytes != plan.root[i].bytes || view.generation != 1 ||
        memcmp(view.volume_uuid, uuid, 16) || memcmp(view.image_sha256, pin, 32) ||
        memcmp(view.image_sha256, plan.root[i].sha256, 32)) return FALSE;
    out = view;
    return TRUE;
}

/* The final raw disk sector may end part-way through a physical block. Verify
 * the signed length, never copy storage padding, and never expose DMA memory. */
using MacRead = INT32 (*)(UINT8, UINT64, UINT32, VOID *);
inline INT32 macReadVerified(const MacExtent &window, const vr_view &view, const vr_crypto &crypto,
                             UINT64 sector, UINT64 count, const UfsUserBufferOps &ops, UINT64 &done,
                             MacRead read, UINT8 *dma, UINT8 *snapshot)
{
    done = 0;
    if (!count || !ops.copyToUser || !read || !dma || !snapshot || dma == snapshot ||
        !view.hashes || view.image_bytes != window.bytes || sector >= window.bytes / 512 ||
        count > window.bytes / 512 - sector) return kUfsStatusBadArgument;
    const UINT64 start = sector * 512, end = start + count * 512;
    for (UINT64 at = start; at < end;) {
        const UINT64 index = at / 4096;
        const UINT64 needed = macBlocks(end) - index;
        const UINT32 blocks = static_cast<UINT32>(needed > 32 ? 32 : needed);
        if (read(0, window.first4k + index, blocks, dma) != kUfsStatusOk) return kUfsStatusIoError;
        memcpy(snapshot, dma, blocks * 4096U);
        for (UINT32 j = 0; j < blocks; ++j) {
            const UINT64 left = window.bytes - (index + j) * 4096;
            if (vr_verify_block(&view, index + j, snapshot + j * 4096U,
                                left < 4096 ? left : 4096, &crypto) != VR_OK) return kUfsStatusIoError;
        }
        const UINT64 upper = (index + blocks) * 4096;
        const UINT64 take = (upper < end ? upper : end) - at;
        if (ops.copyToUser(ops.ctx, done, snapshot + at % 4096, take) != take) return kUfsStatusIoError;
        done += take;
        at += take;
    }
    return kUfsStatusOk;
}

#if DAGU_UFS_READ_ONLY
BOOL macPrepareUsbRoot(MacLayout &layout);
#endif
BOOL macPrepareVerified(const MacLayout &layout);
BOOL macVerifiedExtent(UINT64 first4k, UINT64 blocks4k, UINT64 *bytes);
BOOL macVerifiedIdentity(UINT64 first4k, const CHAR8 *uuid, UINT8 *digest);
INT32 macWindowRead(UINT64 first4k, UINT64 sector, UINT64 count, const UfsUserBufferOps &ops, UINT64 &done);
const MacLayout *macVerifiedLayout();
} // namespace dagu_ufsdisk
