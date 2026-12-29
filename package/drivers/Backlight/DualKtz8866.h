/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* dagu panel backlight: two Kinetic KTZ8866 LED drivers on the QUP wrap1 GENI
 * I2C engines (chip A on SE3 = i2c@a8c000, chip B on SE1 = i2c@a84000, both at
 * slave 0x11), sharing the active-high HWEN pin TLMM 139. The level is the
 * 11-bit value the vendor driver's bl_level_remap table produces; both chips
 * are always given the same one.
 *
 * This header is the whole contract: DualKtz8866.cpp owns the engine windows, the
 * LOG_*(TAG_DISPLAY, DISP_BL, ...) lines and nothing else -- the GCC vote, the HWEN pad and the
 * I2C transfers use the shared Qcom clock, pinctrl and GENI drivers. Bus transactions are polled
 * with a per-transfer timeout. On macOS only the service work loop issues brightness writes. */
#pragma once
#include "types.h"
#ifndef DAGU_MACOS27_BACKLIGHT
#define DAGU_MACOS27_BACKLIGHT 0
#endif
#ifdef __cplusplus
extern "C" {
#endif

/* Raises the shared HWEN pin, prepares both engines and samples brightness.
 * macOS requires both chips to respond. iPadOS keeps the single-engine fallback. */
BOOL dagu_bl_init(void);
/* Clamps to 2047 and remaps through the vendor table. 0 turns both strings off. */
BOOL dagu_bl_set_brightness(UINT32 level_0_to_2047);
/* The last known level. Use dagu_bl_confirmed on macOS to distinguish unknown from dark. */
UINT32 dagu_bl_get_brightness(void);
#if DAGU_MACOS27_BACKLIGHT
typedef BOOL (*DaguBlInterrupted)(VOID *context);
BOOL dagu_bl_apply(UINT32 level, DaguBlInterrupted interrupted, VOID *context);
BOOL dagu_bl_confirmed(UINT32 *level);
#endif

#ifdef __cplusplus
}
#endif
