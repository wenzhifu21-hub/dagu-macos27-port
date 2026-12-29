/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#ifndef DAGU_GOP_MAPPING_H
#define DAGU_GOP_MAPPING_H

#include "types.h"

/* Firmware GOP is a single 32-bit frame. IOSurface source stride and size
 * can be different, including padded rows and 64-bit RGhA pixels. */
static constexpr UINT32 DAGU_MAX_DIMENSION = 16384u;
static constexpr UINT32 DAGU_MAX_STRIDE = DAGU_MAX_DIMENSION * 8u;

struct DaguDisplayMode {
    UINT32 width;
    UINT32 height;
    UINT32 bootStride;
    UINT32 allocSize;
    UINT32 panelSplitX;
    UINT64 bootPhysical;
    BOOL valid;
};

/* Keep firmware fields wide until all checks pass. The CPU blitter uses
 * aligned 32-bit stores and can use 64-bit stores when the row permits. */
static inline BOOL dagu_gop_record_mode(DaguDisplayMode *mode, UINT64 physical,
                                        UINT64 width, UINT64 height, UINT64 stride,
                                        UINT64 offset = 0, UINT64 capacity = 0)
{
    if (!mode || !physical || !width || !height ||
        width > DAGU_MAX_DIMENSION || height > DAGU_MAX_DIMENSION ||
        ((physical | stride) & 3u) || stride < width * 4u ||
        stride > DAGU_MAX_STRIDE || stride > UINT32_MAX / height)
        return false;
    const UINT64 length = stride * height;
    // XNU treats zero v_length as stride * height. Our first pixel is at
    // the base, so a nonzero v_offset would require a different mapping.
    if (offset || (capacity && capacity < length) || physical > UINT64_MAX - length)
        return false;
    if (mode->valid)
        return physical == mode->bootPhysical && width == mode->width &&
               height == mode->height && stride == mode->bootStride && length == mode->allocSize;

    mode->width = (UINT32)width;
    mode->height = (UINT32)height;
    mode->bootStride = (UINT32)stride;
    mode->allocSize = (UINT32)length;
    mode->panelSplitX = (UINT32)width / 2u;
    mode->bootPhysical = physical;
    mode->valid = true;
    return true;
}

/* The provider exposes exactly the recorded range, including row padding.
 * Equal areas do not imply equal axes. Never infer stride by truncating a
 * possibly oversized or non-integral mapping length. */
static inline BOOL dagu_gop_mapping_matches(const DaguDisplayMode &mode,
                                            UINT64 width, UINT64 height,
                                            UINT64 physical, UINTPTR address, UINT64 length)
{
    return mode.valid && width == mode.width && height == mode.height &&
           physical == mode.bootPhysical && address && !(address & 3u) &&
           length == mode.allocSize && length == (UINT64)mode.bootStride * height &&
           length <= UINTPTR_MAX - address;
}

#endif /* DAGU_GOP_MAPPING_H */
