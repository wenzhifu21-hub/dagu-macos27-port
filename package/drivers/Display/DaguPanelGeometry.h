/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#ifndef DAGU_PANEL_GEOMETRY_H
#define DAGU_PANEL_GEOMETRY_H

#include "types.h"

/* dagu 22081281AC, UEFI Platforms/Xiaomi/daguPkg/dagu.dsc (portrait GOP).
 * NativeLegacyDisplay::getDotPitch reads an OSData containing a uint32_t in DPI.
 * The 12.4-inch diagonal gives sqrt(1600^2 + 2560^2) / 12.4 = 243.46 DPI.
 * A different firmware mode has no known physical scale. */
static constexpr UINT32 dagu_panel_dot_pitch(UINT32 width, UINT32 height)
{
    return (width == 1600u && height == 2560u) ? 243u : 0u;
}

#endif /* DAGU_PANEL_GEOMETRY_H */
