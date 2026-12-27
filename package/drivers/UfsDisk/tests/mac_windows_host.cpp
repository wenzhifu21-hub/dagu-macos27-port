/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Production GPT scan, mount policy, verified reader and store bridge, RAM transport only. */
#include "UfsPartitionTable.h"
#include "UfsWriteFence.h"
#if !defined(UFSDISK_HOST_TEST) || !DAGU_MACOS_VERIFIED_ROOT
#error Requires the host test configuration
#endif
#ifdef _WIN32
#define TEST_API extern "C" __declspec(dllexport)
#else
#define TEST_API extern "C"
#endif
using namespace dagu_ufsdisk;

static vr_crypto callbacks;
static int hash(const void *src, size_t n, UINT8 *digest) { return callbacks.sha256(src, n, digest); }
static int verify(const UINT8 *key, const UINT8 *digest, const UINT8 *sig)
{ return callbacks.rsa3072_sha256(key, digest, sig); }
extern "C" const vr_crypto vr_xnu_crypto = {hash, verify};
static UINT8 gpt[5 * 4096], manifest[4096], dma[131072], snapshot[131072];
static const UINT8 *source;
static UINT64 sourceBytes, sourceStart;
static vr_view views[3];
static BOOL ready;
static UINT32 mode;
static WriteFence fence;
static UINT32 writes;

static INT32 readGpt(VOID *, UINT32 lun, UINT64 lba, UINT32 n, VOID *dst)
{
    if (lun) return -1;
    if (lba == 256 && n == 1) memcpy(dst, manifest, 4096);
    else if (lba >= 1 && lba <= 5 && 6 - lba >= n) memcpy(dst, gpt + (lba - 1) * 4096, n * 4096);
    else return -1;
    return kUfsStatusOk;
}

TEST_API int initFixture(const vr_crypto *crypto, const UINT8 *outer, const UINT8 *directory,
                         const UINT8 *key, const UINT8 *pins, const UINT8 *ids, const UINT8 **policies)
{
    ready = FALSE;
    memcpy(gpt, outer, sizeof(gpt));
    memcpy(manifest, directory, sizeof(manifest));
    callbacks = *crypto;
    UfsPartitionIo io{nullptr, readGpt};
    UnixnuDiskGeometry geom{};
    if (!partitionScanAndValidateWithBackend(&io, &geom, nullptr)) return 0;
    const MacLayout *layout = partitionTableInstance()->macLayout();
    if (!layout || geom.innerGptValid || geom.disk0First4k != 512 || layout->dataBlocks4k != 4194433 ||
        layout->dataFirst4k != 256 + (47ULL << 18) - 4194433) return -1;
    for (unsigned i = 0; i < 3; ++i)
        if (!macOpenPolicy(*layout, i, policies[i], key, pins + i * 32, ids + i * 16,
                           vr_xnu_crypto, views[i])) return -2;
    ready = TRUE;
    return 1;
}

static INT32 readRaw(UINT8 lun, UINT64 lba, UINT32 n, VOID *dst)
{
    if (lun || lba < sourceStart || lba - sourceStart >= macBlocks(sourceBytes)) return -1;
    const UINT64 offset = (lba - sourceStart) * 4096;
    if (n > macBlocks(sourceBytes - offset)) return -1;
    memset(dst, 0xa5, n * 4096);
    memcpy(dst, source + offset, sourceBytes - offset < n * 4096 ? sourceBytes - offset : n * 4096);
    return kUfsStatusOk;
}
static UINT64 copy(VOID *dst, UINT64 offset, const VOID *src, UINT64 n)
{
    memcpy(static_cast<UINT8 *>(dst) + offset, src, n);
    return n;
}
TEST_API INT32 testRead(UINT32 i, const UINT8 *data, UINT64 size, UINT64 sector, UINT64 count,
                        UINT8 *out, UINT64 *done)
{
    if (!ready || i >= 3) return -1;
    const MacExtent &root = partitionTableInstance()->macLayout()->root[i];
    if (size != root.bytes) return -1;
    source = data;
    sourceBytes = size;
    sourceStart = root.first4k;
    const UfsUserBufferOps ops{out, nullptr, copy};
    return macReadVerified(root, views[i], vr_xnu_crypto, sector, count, ops, *done, readRaw, dma, snapshot);
}

extern "C" int PE_parse_boot_argn(const char *name, void *dst, int size)
{
    if (strcmp(name, "data-persist") || size != 4) return 0;
    memcpy(dst, &mode, 4);
    return 1;
}
namespace dagu_ufsdisk {
const MacLayout *macVerifiedLayout() { return ready ? partitionTableInstance()->macLayout() : nullptr; }
BOOL halIsReady() { return TRUE; }
BOOL halRegisterDiskFence(UINT64 first, UINT64 n) { return fence.openDisk(first, n); }
INT32 halWrite4k(UINT8 lun, UINT64 lba, UINT32 n, const VOID *, BOOL)
{
    ++writes;
    return fence.allows(lun, lba, n) ? 0 : -1;
}
INT32 halRead4k(UINT8 lun, UINT64 lba, UINT32 n, VOID *)
{
    const auto *m = macVerifiedLayout();
    return m && !lun && lba >= m->dataFirst4k && lba + n <= m->dataFirst4k + m->dataBlocks4k ? 0 : -1;
}
INT32 halSyncCache() { return fence.isDiskOpen() ? 0 : -1; }
}
extern "C" {
int native_ufs_store_open(UINT64, UINT64 *, const CHAR8 **);
int native_ufs_store_read(UINT64, UINT32, VOID *);
int native_ufs_store_write(UINT64, UINT32, const VOID *);
int native_ufs_store_write_cached(UINT64, UINT32, const VOID *);
int native_ufs_store_sync();
unsigned native_ufs_store_gpt_check();
}
TEST_API int testStore(unsigned requested)
{
    if (!ready) return 1;
    mode = requested;
    UINT64 first = 0;
    const auto *m = macVerifiedLayout();
    if (native_ufs_store_open(kMacDataBlocks - 1, &first, nullptr)) return 2;
    if (native_ufs_store_gpt_check()) return 3;
    gpt[4100] ^= 1;
    if (!native_ufs_store_gpt_check() || native_ufs_store_open(kMacDataBlocks, &first, nullptr)) return 4;
    gpt[4100] ^= 1;
    const bool rw = requested == 2 && !DAGU_UFS_READ_ONLY;
    const bool open = requested == 1 || rw;
    if (bool(native_ufs_store_open(kMacDataBlocks, &first, nullptr)) != open) return 5;
    if (open && first != m->dataFirst4k) return 6;
    if (native_ufs_store_open(kMacDataBlocks, &first, nullptr)) return 7;
    if (bool(native_ufs_store_read(0, 1, dma)) != open || native_ufs_store_read(kMacDataBlocks, 1, dma)) return 8;
    if (native_ufs_store_write(kMacDataBlocks - 1, 2, dma) || native_ufs_store_write(UINT64_MAX, 1, dma)) return 9;
    if (bool(native_ufs_store_write(0, 1, dma)) != rw ||
        bool(native_ufs_store_write_cached(kMacDataBlocks - 1, 1, dma)) != rw) return 10;
    if (bool(native_ufs_store_sync()) != rw || writes != (rw ? 2U : 0U)) return 11;
    if (fence.allows(0, m->root[0].first4k, 1) || fence.allows(0, m->dataFirst4k + kMacDataBlocks, 1)) return 12;
    return 0;
}
