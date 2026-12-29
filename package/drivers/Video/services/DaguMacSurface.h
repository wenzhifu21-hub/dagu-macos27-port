/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* 26C5035r only. macos27_video.py checks the owning kext, functions and
 * linked adapters. No private IOSurface layout or unsigned function tables. */
#ifndef DAGU_MAC_SURFACE_H
#define DAGU_MAC_SURFACE_H

#include "types.h"
#include "DaguVideoSurface.h"

namespace dagu_video {

extern "C" {
VOID *dagu_video_surface_lookup(VOID *root, UINT32 id, VOID *task);
INT32 dagu_video_surface_lock(VOID *surface, UINT32 options);
INT32 dagu_video_surface_unlock(VOID *surface, UINT32 options);
VOID *dagu_video_surface_memory(const VOID *surface);
UINT32 dagu_video_surface_id(const VOID *surface);
UINT32 dagu_video_surface_format(const VOID *surface);
UINT32 dagu_video_surface_count(const VOID *surface);
UINT64 dagu_video_surface_offset(const VOID *surface, UINT32 plane);
UINT64 dagu_video_surface_plane_size(const VOID *surface, UINT32 plane);
UINT64 dagu_video_surface_width(const VOID *surface, UINT32 plane);
UINT64 dagu_video_surface_height(const VOID *surface, UINT32 plane);
UINT64 dagu_video_surface_bpr(const VOID *surface, UINT32 plane);
UINT64 dagu_video_surface_allocation(const VOID *surface);
UINT64 dagu_video_surface_alloc_offset(const VOID *surface);
const VOID *dagu_video_surface_protection(const VOID *surface);
UINT8 dagu_video_surface_compression(const VOID *surface, UINT32 plane);
bool dagu_video_surface_tiled(VOID *surface);
}

// Call under the surface lock. Only map linear, unprotected allocations
// starting at the descriptor's origin. A video ring has no image planes.
static inline bool MacSurfaceMappable(VOID *surface)
{
    if (!surface || dagu_video_surface_protection(surface) || dagu_video_surface_tiled(surface) ||
        dagu_video_surface_alloc_offset(surface)) return false;
    const UINT32 count = dagu_video_surface_count(surface);
    if (count > kSurfaceMaxPlanes) return false;
    for (UINT32 i = 0; i < count; ++i)
        if (dagu_video_surface_compression(surface, i)) return false;
    return true;
}

// Never expose padding beyond the reported surface allocation. All dimensions
// and offsets are 64-bit on the wire. Narrow only after checking every plane.
static inline INT32 MacSurfaceGeometry(VOID *surface, MappedSurface *out)
{
    if (!out || !out->surface_id || !MacSurfaceMappable(surface) ||
        dagu_video_surface_id(surface) != out->surface_id) return kSurfaceErrGeometry;
    const UINT64 capacity = dagu_video_surface_allocation(surface);
    const UINT32 count = dagu_video_surface_count(surface);
    const UINT32 format = dagu_video_surface_format(surface);
    if (!capacity || capacity > out->size || count > kSurfaceMaxPlanes) return kSurfaceErrGeometry;
    SurfacePlaneInfo planes[kSurfaceMaxPlanes] = {};
    UINT64 previousEnd = 0;
    for (UINT32 i = 0; i < (count ? count : 1u); ++i) {
        const UINT64 width = dagu_video_surface_width(surface, i);
        const UINT64 height = dagu_video_surface_height(surface, i);
        const UINT64 stride = dagu_video_surface_bpr(surface, i);
        const UINT64 offset = dagu_video_surface_offset(surface, i);
        const UINT64 length = dagu_video_surface_plane_size(surface, i);
        if (offset < previousEnd || offset >= capacity || !length || length > capacity - offset ||
            width > 0xffffffffu || height > 0xffffffffu || stride > 0xffffffffu)
            return kSurfaceErrGeometry;
        if (!count && !width && !height && !stride) {
            if (format || offset || length != capacity) return kSurfaceErrGeometry;
        } else {
            if (!width || !height || stride < width || height > length / stride)
                return kSurfaceErrGeometry;
        }
        planes[i] = {static_cast<UINT32>(width), static_cast<UINT32>(height),
                     static_cast<UINT32>(stride), static_cast<UINT32>(offset),
                     static_cast<UINT32>(length)};
        previousEnd = offset + length;
    }
    if (count == 2u) {
        const auto &y = planes[0];
        const auto &uv = planes[1];
        if ((format != kPixelFmt420v && format != kPixelFmt420f) ||
            (y.width & 1u) || (y.height & 1u) || uv.width != y.width / 2u ||
            uv.height != y.height / 2u || uv.bytes_per_row < y.width) return kSurfaceErrGeometry;
    } else if (planes[0].width && format != kPixelFmtL008 &&
               !(count == 0 && format == 0 && planes[0].height == 1u &&
                 !planes[0].offset && planes[0].bytes_per_row == capacity)) {
        return kSurfaceErrGeometry;
    }
    out->size = static_cast<UINT32>(capacity);
    out->width = planes[0].width;
    out->height = planes[0].height;
    out->pixel_format = format;
    out->plane_count = count;
    for (UINT32 i = 0; i < kSurfaceMaxPlanes; ++i) out->planes[i] = planes[i];
    return kSurfaceOk;
}

} // namespace dagu_video
#endif
