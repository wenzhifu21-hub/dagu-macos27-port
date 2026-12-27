/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Experimental external macOS root selection. No MMIO, EFI, transfer ring,
 * SCSI write commands, generic raw device API or fallback to internal UFS. */
#pragma once
#include "../UsbBotReadOnly.h"

#if !DAGU_UFS_READ_ONLY || !DAGU_MACOS_VERIFIED_ROOT
#error External root requires the read-only macOS storage profile
#endif

namespace dagu_ufsdisk::experimental {

/* Copied at enumeration, not pointers into controller DMA. The host owns
 * configuration, endpoint setup, speed detection and generation tracking. */
struct HsBotDevice {
    UINT64 generation;
    BOOL highSpeed;
    BOOL directAttached;
    UINT8 activeConfiguration;
    UINT8 device[18];
    UINT8 config[32];
    UINTN deviceBytes;
    UINTN configBytes;
};

/* All three GUIDs use the GPT on-disk byte order. Pins are independently
 * provisioned by the caller, never discovered from the medium being tested.
 * They prevent accidental selection. Only VerifiedRoot authenticates bytes. */
struct UsbDiskPin {
    UINT16 vendor;
    UINT16 product;
    UINT32 sectorBytes;
    UINT64 sectorCount;
    UINT8 diskGuid[16];
    UINT8 partitionGuid[16];
    UINT8 typeGuid[16];
};

inline BOOL validUsbDiskPin(const UsbDiskPin &pin)
{
    return pin.vendor && pin.vendor != 0xffff && pin.product != 0xffff &&
           (pin.sectorBytes == 512 || pin.sectorBytes == 4096) &&
           pin.sectorCount <= 0xffffffffULL &&
           pin.sectorCount > UFSDISK_UNIXNU_TOTAL_BLOCKS_4K * (4096 / pin.sectorBytes) + 2 &&
           ufsEntryTypeNonZero(pin.diskGuid) && ufsEntryTypeNonZero(pin.partitionGuid) &&
           ufsEntryTypeNonZero(pin.typeGuid) && memcmp(pin.diskGuid, pin.partitionGuid, 16) &&
           memcmp(pin.diskGuid, pin.typeGuid, 16) && memcmp(pin.partitionGuid, pin.typeGuid, 16);
}

/* Direct-attached USB 2.0 high speed, one configuration, one interface
 * (alternate zero), two 512-byte bulk endpoints. No hub, composite or UAS
 * fallback. Never infer the active configuration from a descriptor alone. */
inline BOOL validateHsBot(const HsBotDevice &d, const UsbDiskPin &pin, const UsbBotPipes &pipes)
{
    if (!validUsbDiskPin(pin) || !d.highSpeed || !d.directAttached || !d.generation ||
        d.generation != pipes.generation || d.deviceBytes != sizeof(d.device) ||
        d.configBytes != sizeof(d.config)) return FALSE;
    const UINT8 *dev = d.device;
    if (dev[0] != 18 || dev[1] != 1 || ufsLoadLe16(dev + 2) < 0x0200 ||
        ufsLoadLe16(dev + 2) >= 0x0300 || dev[4] || dev[5] || dev[6] ||
        dev[7] != 64 || ufsLoadLe16(dev + 8) != pin.vendor ||
        ufsLoadLe16(dev + 10) != pin.product || dev[17] != 1) return FALSE;
    const UINT8 *cfg = d.config;
    if (cfg[0] != 9 || cfg[1] != 2 || ufsLoadLe16(cfg + 2) != sizeof(d.config) ||
        cfg[4] != 1 || !cfg[5] || cfg[5] != d.activeConfiguration ||
        (cfg[7] & 0x9f) != 0x80 || cfg[8] > 250) return FALSE;
    const UINT8 *iface = cfg + 9;
    if (iface[0] != 9 || iface[1] != 4 || iface[2] || iface[3] || iface[4] != 2 ||
        iface[5] != 8 || iface[6] != 6 || iface[7] != 0x50 ||
        iface[5] != pipes.interfaceClass || iface[6] != pipes.subclass ||
        iface[7] != pipes.protocol) return FALSE;
    UINT8 in = 0, out = 0;
    for (UINT32 i = 0; i < 2; ++i) {
        const UINT8 *ep = cfg + 18 + 7 * i;
        if (ep[0] != 7 || ep[1] != 5 || !(ep[2] & 15) || (ep[2] & 0x70) ||
            ep[3] != 2 || ufsLoadLe16(ep + 4) != 512) return FALSE;
        UINT8 &target = (ep[2] & 0x80) ? in : out;
        if (target) return FALSE;
        target = ep[2];
    }
    return in && out && in == pipes.bulkIn && out == pipes.bulkOut;
}

struct UsbGptWorkspace {
    UINT8 primary[4096], backup[4096];
    UINT8 table[128 * 128], mirror[128 * 128];
};
struct UsbExtent {
    UINT32 first;
    UINT32 sectors;
};

namespace usb_gpt {
inline BOOL zeros(const UINT8 *p, UINTN n)
{
    for (UINTN i = 0; i < n; ++i) if (p[i]) return FALSE;
    return TRUE;
}

inline BOOL exactRead(const UsbReadSource &src, UINT32 lba, UINT32 sectors, UINT8 *out)
{
    UINT32 done = 0;
    return lba < src.sectorCount && sectors && sectors <= src.sectorCount - lba &&
           src.read(src.context, src.generation, lba, sectors, out, &done) == kUfsStatusOk &&
           done == sectors * src.sectorBytes;
}

/* The existing UFS GPT helper intentionally expects a primary header.
 * Check a canonical 92-byte backup against that verified primary, including
 * the swapped LBAs, relocated table and backup's own CRC. */
inline BOOL mirrorHeader(const UINT8 *primary, UINT8 *backup, UINT32 width,
                         UINT32 last, UINT32 tableSectors)
{
    if (memcmp(primary, backup, 16) || memcmp(primary + 20, backup + 20, 4) ||
        memcmp(primary + 40, backup + 40, 32) || memcmp(primary + 80, backup + 80, 12) ||
        ufsLoadLe64(backup + 24) != last || ufsLoadLe64(backup + 32) != 1 ||
        ufsLoadLe64(backup + 72) != last - tableSectors ||
        !zeros(backup + 92, width - 92)) return FALSE;
    const UINT32 crc = ufsLoadLe32(backup + 16);
    ufsStoreLe32(backup + 16, 0);
    return crc == ufsCrc32(backup, 92);
}

inline BOOL selectEntry(const UINT8 *table, const GptHeaderFields &h,
                        const UsbDiskPin &pin, UsbExtent &out)
{
    UsbExtent found{};
    for (UINT32 i = 0; i < h.entryCount; ++i) {
        const UINT8 *e = table + i * 128;
        if (!ufsEntryTypeNonZero(e)) {
            if (!zeros(e, 128)) return FALSE;
            continue;
        }
        const UINT64 start = ufsLoadLe64(e + 32), end = ufsLoadLe64(e + 40);
        if (!ufsEntryTypeNonZero(e + 16) || !memcmp(e + 16, pin.diskGuid, 16) ||
            start < h.firstUsableLba || end > h.lastUsableLba || start > end) return FALSE;
        for (UINT32 j = 0; j < i; ++j) {
            const UINT8 *other = table + j * 128;
            if (!ufsEntryTypeNonZero(other)) continue;
            if (!memcmp(other + 16, e + 16, 16) ||
                (start <= ufsLoadLe64(other + 40) && end >= ufsLoadLe64(other + 32))) return FALSE;
        }
        if (memcmp(e + 16, pin.partitionGuid, 16)) continue;
        const UINT32 ratio = 4096 / pin.sectorBytes;
        if (found.sectors || memcmp(e, pin.typeGuid, 16) || start % ratio ||
            end - start + 1 != UFSDISK_UNIXNU_TOTAL_BLOCKS_4K * ratio) return FALSE;
        found = {static_cast<UINT32>(start), static_cast<UINT32>(end - start + 1)};
    }
    if (!found.sectors) return FALSE;
    out = found;
    return TRUE;
}
} // namespace usb_gpt

/* Read only the canonical protective MBR, both GPT headers and two copies of
 * the 16 KiB table. Every LBA used here comes from capacity, never a pointer
 * supplied by untrusted media. No searching for SHNGROOT magic on other disks. */
inline BOOL locateUsbRoot(const UsbReadSource &src, const UsbDiskPin &pin,
                          UsbGptWorkspace &ws, UsbExtent &extent)
{
    using namespace usb_gpt;
    extent = {};
    if (!validUsbDiskPin(pin) || !src.context || !src.read || !src.generation ||
        src.sectorCount != pin.sectorCount || src.sectorBytes != pin.sectorBytes) return FALSE;
    const UINT32 width = src.sectorBytes;
    const UINT32 last = static_cast<UINT32>(src.sectorCount - 1);
    const UINT32 n = sizeof(ws.table) / width;
    UINT8 *p = ws.primary;
    if (!exactRead(src, 0, 1, p) || p[510] != 0x55 || p[511] != 0xaa ||
        p[446] || p[450] != 0xee || ufsLoadLe32(p + 454) != 1 ||
        ufsLoadLe32(p + 458) != last || !zeros(p + 462, 48)) return FALSE;
    GptHeaderFields h{};
    if (!exactRead(src, 1, 1, p) || !parseAndVerifyGptHeader(p, width, 1, &h, nullptr) ||
        h.headerBytes != 92 || ufsLoadLe32(p + 8) != 0x10000 || ufsLoadLe32(p + 20) ||
        !zeros(p + 92, width - 92) || h.backupLba != last || h.entriesLba != 2 ||
        h.entryCount != 128 || h.entrySize != 128 || h.firstUsableLba < 2 + n ||
        h.lastUsableLba >= last - n || memcmp(p + 56, pin.diskGuid, 16)) return FALSE;
    if (!exactRead(src, last, 1, ws.backup) || !mirrorHeader(p, ws.backup, width, last, n) ||
        !exactRead(src, 2, n, ws.table) || ufsCrc32(ws.table, sizeof(ws.table)) != h.entriesCrc ||
        !exactRead(src, last - n, n, ws.mirror) || memcmp(ws.table, ws.mirror, sizeof(ws.table)))
        return FALSE;
    return selectEntry(ws.table, h, pin, extent);
}

enum class UsbProbe {
    Untried, Descriptor, Transport, Partition, Directory, Candidate, AlreadyAttempted
};

/* Keep this object alive while policy staging and verified reads use it.
 * The host owns ws outside the kernel stack and may release it after open.
 * A Candidate is still UNTRUSTED. Use macOpenPolicy on all three envelopes
 * before publication and macReadVerified on every user-facing read. */
class UsbStorage {
public:
    constexpr UsbStorage() = default;
    UsbStorage(const UsbStorage &) = delete;
    UsbStorage &operator=(const UsbStorage &) = delete;

    UsbProbe openUsbRoot(const HsBotDevice &dev, const UsbDiskPin &pin, const UsbBotPipes &pipes,
                         const vr_crypto &crypto, UsbGptWorkspace &ws)
    {
        if (stage_ != UsbProbe::Untried) return UsbProbe::AlreadyAttempted;
        stage_ = UsbProbe::Descriptor;
        if (!crypto.sha256 || !validateHsBot(dev, pin, pipes)) return stage_;
        stage_ = UsbProbe::Transport;
        if (!bot_.probe(pipes)) return stage_;
        stage_ = UsbProbe::Partition;
        const UsbReadSource src = bot_.source();
        UsbExtent extent{};
        if (locateUsbRoot(src, pin, ws, extent)) {
            stage_ = UsbProbe::Directory;
            if (reader_.open(src, extent.first, extent.sectors, crypto, ws.primary, sizeof(ws.primary)))
                stage_ = UsbProbe::Candidate;
        }
        memset(&ws, 0, sizeof(ws));
        return stage_;
    }

    const MacLayout *candidateLayout() const { return reader_.layout(); }

    INT32 read4k(UINT8 lun, UINT64 first, UINT32 blocks, VOID *out)
    {
        return reader_.read4k(lun, first, blocks, out);
    }

private:
    UsbBotReadOnly bot_{};
    UsbRootReader reader_{};
    UsbProbe stage_ = UsbProbe::Untried;
};

template <UsbStorage &Storage>
inline INT32 usbStorageRead4k(UINT8 lun, UINT64 first, UINT32 blocks, VOID *out)
{
    return Storage.read4k(lun, first, blocks, out);
}
} // namespace dagu_ufsdisk::experimental
