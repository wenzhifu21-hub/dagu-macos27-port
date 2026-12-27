// SPDX-License-Identifier: BSD-2-Clause-Patent
// Copyright (c) 2026, UniXNU contributors. Adapted from the pipa 26C5035r
// LegacyDefaultSurface27 factory. The original family owns the returned reference.
#include <IOKit/IOMemoryDescriptor.h>
#include <libkern/c++/OSDictionary.h>
#include <libkern/c++/OSNumber.h>
#include "types.h"

extern "C" IOMemoryDescriptor *native_legacy_surface_descriptor(OSObject *);
extern "C" OSObject *native_legacy_surface_create(OSObject *, VOID *, OSDictionary *);
extern "C" IOReturn native_legacy_surface_allocate(OSObject *);
extern "C" UINT64 native_legacy_surface_width(OSObject *);
extern "C" UINT64 native_legacy_surface_height(OSObject *);
extern "C" UINT64 native_legacy_surface_stride(OSObject *);
extern "C" UINT64 native_legacy_surface_allocation(OSObject *);
extern "C" UINT32 native_legacy_surface_format(OSObject *);
extern "C" UINT32 native_legacy_surface_planes(OSObject *);

extern "C" OSObject *native_legacy_default_surface_create(OSObject *root, UINT32 width, UINT32 height)
{
    if (!root || !width || !height || width > 16384 || height > 16384) return nullptr;
    constexpr UINT32 bgra = 0x42475241;
    const UINT64 stride = (UINT64(width) * 4 + 127) & ~UINT64(127);
    const UINT64 bytes = (stride * height + 4095) & ~UINT64(4095);
    OSDictionary *properties = OSDictionary::withCapacity(6);
    if (!properties) return nullptr;
    const CHAR8 *keys[] = {"IOSurfaceWidth", "IOSurfaceHeight", "IOSurfaceBytesPerRow",
                           "IOSurfaceBytesPerElement", "IOSurfacePixelFormat", "IOSurfaceAllocSize"};
    const UINT64 values[] = {width, height, stride, 4, bgra, bytes};
    BOOL valid = true;
    for (unsigned i = 0; i < 6 && valid; ++i) {
        OSNumber *number = OSNumber::withNumber(values[i], 64);
        valid = number && properties->setObject(keys[i], number);
        if (number) number->release();
    }
    OSObject *surface = valid ? native_legacy_surface_create(root, nullptr, properties) : nullptr;
    properties->release();
    if (!surface) return nullptr;
    if (native_legacy_surface_allocate(surface) == kIOReturnSuccess) {
        IOMemoryDescriptor *memory = native_legacy_surface_descriptor(surface);
        const UINT64 size = native_legacy_surface_allocation(surface);
        if (memory && size >= bytes && memory->getLength() >= size &&
            native_legacy_surface_width(surface) == width && native_legacy_surface_height(surface) == height &&
            native_legacy_surface_stride(surface) == stride && native_legacy_surface_format(surface) == bgra &&
            native_legacy_surface_planes(surface) == 0) return surface;
    }
    surface->release();
    return nullptr;
}
