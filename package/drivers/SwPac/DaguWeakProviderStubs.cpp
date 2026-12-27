/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Build-only bridges for weak imports which the static prelink cannot leave
 * unresolved. These are strong definitions. A successful link does not prove
 * availability of any of the corresponding services. */
#include "types.h"

extern "C" {
#ifdef DAGU_DISPLAY_BOOTSTRAP
// Only the candidate without Display, Touch or Sensors needs these symbols.
volatile UINT32 native_legacy_panel_off = 0;
volatile UINT32 native_legacy_formats[10] = {0};
VOID native_legacy_direct_snapshot(VOID) {}
INT32 dagu_hid_button_send(UINT32) { return -1; }
BOOL dagu_sensors_handle_command(const CHAR8 *, VOID (*)(VOID *, const CHAR8 *), VOID *) { return false; }
VOID dagu_sensors_probe(VOID) {}
VOID dagu_touch_probe(VOID) {}
#endif

volatile unsigned int native_external_display_active = 0;
volatile unsigned int sheng_system_sleeping = 0;

long native_exit_trace(void) { return -1; }
long native_ufs_store_readv(void) { return -1; }
}

/* The GPU base is supplied by the selected profile's original graphics family. */
extern "C" {
volatile unsigned long arm64_platform_idle_enter_hook = 0;
volatile unsigned long arm64_platform_idle_resume_hook = 0;
void native_aks_call_detail(void) {}
void native_aks_per_user_not_found(void) {}
void native_aks_soft_screen_lock(void) {}
}
