/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "UfsDiskAbi.h"
#if DAGU_MACOS_VERIFIED_ROOT
#include "UfsMacWindows.h"
#if DAGU_UFS_READ_ONLY
#include "../../Usb/DaguUsbRoot.h"
extern "C" bool dagu_usb_root_read_pages(UINT64, UINT32, VOID *);
extern "C" VOID dagu_usb_debug_probe(VOID);
#endif
#include "UfsDmaPool.h"
#include "dagu_root_pins.h"
#include <libkern/crypto/sha2.h>
#include <sys/param.h>
#include <vm/vm_kern.h>
/* xnu-12377 vm_kern_xnu.h:753 combines kmr_flags_t and kmem_flags_t.
 * Keep the C++20 diagnostic active for all device code. */
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-enum-enum-conversion"
#include <vm/vm_kern_xnu.h>
#pragma clang diagnostic pop
#include <mach/mach_vm.h>

extern "C" const struct vr_crypto vr_xnu_crypto;
extern "C" const UINT8 verified_root_key[VR_KEY_BYTES];

namespace dagu_ufsdisk {
namespace {
struct Policy {
    vr_view view;
    vm_offset_t storage;
    vm_size_t allocated;
    UINT8 digest[48];
    CHAR8 uuid[37];
};
Policy gPolicies[3];
MacLayout gLayout;
BOOL gVerified;
UfsDmaPool gTransport;
UfsDmaPool gSnapshot;

#if DAGU_UFS_READ_ONLY
// Synthetic nonzero base used only to reuse the six-extent bounds checks.
// File offset zero is the SHNGROOT header, never a GPT or a UFS address.
constexpr UINT64 kUsbBase = 256;
IOLock *gSerialLock;
INT32 readUsb(UINT8 lun, UINT64 first, UINT32 count, VOID *dst)
{
    if (lun || !dst || first < kUsbBase || !gSerialLock) return kUfsStatusBadArgument;
    IOLockLock(gSerialLock);
    const bool ok = dagu_usb_root_read_pages(first - kUsbBase, count, dst);
    IOLockUnlock(gSerialLock);
    return ok ? kUfsStatusOk : kUfsStatusIoError;
}
#endif

// Selected once before any policy is authenticated or any device is published.
MacRead gReader;

/* Only trusted compile-time pins identify a slot. Verify the complete envelope
 * before serving a single block. Its wired pages live for the life of the kernel. */
BOOL preparePolicy(unsigned i, UINT8 *dma)
{
    Policy &p = gPolicies[i];
    const MacExtent &extent = gLayout.policy[i];
    p.allocated = round_page(static_cast<vm_size_t>(extent.bytes));
    if (p.allocated < extent.bytes || kmem_alloc(kernel_map, &p.storage, p.allocated,
            static_cast<kma_flags_t>(KMA_KOBJECT | KMA_DATA), VM_KERN_MEMORY_SECURITY) != KERN_SUCCESS) {
        p.storage = 0;
        return FALSE;
    }
    UINT8 *data = reinterpret_cast<UINT8 *>(p.storage);
    for (UINT64 offset = 0; offset < extent.bytes;) {
        const UINT64 left = extent.bytes - offset;
        const UINTN chunk = left < UfsDmaPool::kBufferBytes ? left : UfsDmaPool::kBufferBytes;
        if (gReader(0, extent.first4k + offset / 4096, static_cast<UINT32>(macBlocks(chunk)),
                      dma) != kUfsStatusOk) return FALSE;
        memcpy(data + offset, dma, chunk);
        offset += chunk;
    }
    if (mach_vm_protect(kernel_map, p.storage, p.allocated, TRUE, VM_PROT_READ) != KERN_SUCCESS ||
        !macOpenPolicy(gLayout, i, data, verified_root_key, dagu_root_sha256[i], dagu_root_uuid[i],
                       vr_xnu_crypto, p.view)) return FALSE;
    SHA384_CTX ctx;
    SHA384_Init(&ctx);
    SHA384_Update(&ctx, data, extent.bytes);
    SHA384_Final(p.digest, &ctx);
    const CHAR8 hex[] = "0123456789ABCDEF";
    UINTN pos = 0;
    for (UINTN j = 0; j < 16; ++j) {
        if (j == 4 || j == 6 || j == 8 || j == 10) p.uuid[pos++] = '-';
        p.uuid[pos++] = hex[p.view.volume_uuid[j] >> 4];
        p.uuid[pos++] = hex[p.view.volume_uuid[j] & 15];
    }
    p.uuid[pos] = 0;
    return TRUE;
}

int indexOf(UINT64 first)
{
    if (!__atomic_load_n(&gVerified, __ATOMIC_ACQUIRE)) return -1;
    for (int i = 0; i < 3; ++i) if (gLayout.root[i].first4k == first) return i;
    return -1;
}
} // namespace

#if DAGU_UFS_READ_ONLY
BOOL macPrepareUsbRoot(MacLayout &layout)
{
    if (gReader || gSerialLock) return FALSE;
    gSerialLock = IOLockAlloc();
    if (!gSerialLock) return FALSE;
    gReader = readUsb;
    dagu_usb_debug_probe();
    static UINT8 header[4096];
    UnixnuDiskGeometry geom{};
    geom.valid = TRUE;
    geom.unixnuFirst4k = kUsbBase;
    geom.unixnuBlocks4k = UFSDISK_UNIXNU_TOTAL_BLOCKS_4K;
    geom.logReserveBlocks4k = UFSDISK_LOGRESERVE_BLOCKS_4K;
    geom.logReserveFirst4k = kUsbBase + geom.unixnuBlocks4k - geom.logReserveBlocks4k;
    const bool ok = readUsb(0, kUsbBase, 1, header) == kUfsStatusOk &&
                    macParseLayout(header, 4096, geom, vr_xnu_crypto, layout) &&
                    layout.imageBytes == dagu_cdc::rootBytes;
    return ok && macPrepareVerified(layout);
}
#endif

BOOL macPrepareVerified(const MacLayout &layout)
{
    if (__atomic_load_n(&gVerified, __ATOMIC_ACQUIRE) || !gTransport.init()) return FALSE;
    if (!gReader) gReader = halRead4k;
    gLayout = layout;
    UINT8 *dma = gTransport.acquire();
    BOOL ok = dma && gSnapshot.init();
    for (unsigned i = 0; i < 3 && ok; ++i) ok = preparePolicy(i, dma);
    if (dma) gTransport.release(dma);
    if (!ok) {
        for (auto &policy : gPolicies) {
            if (policy.storage) kmem_free(kernel_map, policy.storage, policy.allocated);
            policy = {};
        }
        gSnapshot.destroy();
        gTransport.destroy();
        return FALSE;
    }
    __atomic_store_n(&gVerified, TRUE, __ATOMIC_RELEASE);
    return TRUE;
}

const MacLayout *macVerifiedLayout()
{
    return __atomic_load_n(&gVerified, __ATOMIC_ACQUIRE) ? &gLayout : nullptr;
}

BOOL macVerifiedExtent(UINT64 first, UINT64 blocks, UINT64 *bytes)
{
    const int i = indexOf(first);
    if (i < 0 || !bytes || blocks != macBlocks(gLayout.root[i].bytes)) return FALSE;
    *bytes = gLayout.root[i].bytes;
    return TRUE;
}

BOOL macVerifiedIdentity(UINT64 first, const CHAR8 *uuid, UINT8 *digest)
{
    const int i = indexOf(first);
    if (i < 0 || !uuid || strcmp(gPolicies[i].uuid, uuid)) return FALSE;
    if (digest) memcpy(digest, gPolicies[i].digest, 48);
    return TRUE;
}

INT32 macWindowRead(UINT64 first, UINT64 sector, UINT64 count, const UfsUserBufferOps &ops, UINT64 &done)
{
    done = 0;
    const int i = indexOf(first);
    if (i < 0) return kUfsStatusNotReady;
    UINT8 *dma = gTransport.acquire();
    if (!dma) return kUfsStatusNotReady;
    UINT8 *snapshot = gSnapshot.acquire();
    const INT32 status = macReadVerified(gLayout.root[i], gPolicies[i].view, vr_xnu_crypto, sector,
                                        count, ops, done, gReader, dma, snapshot);
    if (snapshot) gSnapshot.release(snapshot);
    gTransport.release(dma);
    return status;
}
} // namespace dagu_ufsdisk
#endif
