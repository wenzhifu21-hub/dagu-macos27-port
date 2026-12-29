/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Board glue for the dagu (Xiaomi Pad 5 Pro 12.4, SM8250 "kona") touch screen, as three pieces that only meet
 * through this header:
 *
 *   DaguHidInput.cpp      the owned IOHIDDevice(s) and dagu_hid_touch_send();
 *   DaguTouchRuntime.cpp  the kernel thread that maps GCC/TLMM/QUP/SE4, probes the HX83121A and polls it when the
 *                         interrupt line is low, calling dagu_hid_touch_send() with each decoded frame;
 *   DaguTouchProbe.cpp    the boot-arg gate (`dagu-touch=1`): registers the HID classes between preModLoad and
 *                         postModLoad, starts the poll thread and then waits for IOHIDResource.
 *
 * Wire and pin facts live in DaguTouchBoard.h / GeniSpi.h / Hx83121.h (owned by the hardware layer); nothing here
 * touches a register. */
#ifndef DAGU_HID_INPUT_H
#define DAGU_HID_INPUT_H
#include "types.h"
#include "Hx83121.h"

#ifdef __cplusplus
#include <IOKit/IOService.h>
extern "C" {
#endif

/* ---- the digitizer service ---- */

/* Start the main HID device and optional macOS touch screen under the same IOHIDResource.
 * Called once. Success indicates main-device readiness, independent of screen binding. */
BOOL dagu_hid_input_start(IOService *provider);

/* Hands one decoded frame to the event driver as an input Report ID 3. Fingers that were down in the previous report
 * and are gone from this one get an explicit tip-up at their last position. Must not be called from an interrupt; the
 * poll thread calls it only. Returns the IOReturn of the transfer (kIOReturnSuccess when a report went out). */
INT32 dagu_hid_touch_send(const HxTouchFrame *frame);

/* Lifts every finger the last submitted report left down with one explicit all-up report (each at its last
 * reported position) and clears the committed state. A no-op when nothing is down. Used by the runtime when
 * the read path faults or the controller is reset, so a lost release packet cannot leave a finger stuck.
 * Must not be called from an interrupt. Returns the IOReturn of the transfer (kIOReturnSuccess when no
 * finger was down or the all-up report went out; on failure the old state is kept for a later retry). */
INT32 dagu_hid_touch_release_all(void);

/* Zero if the optional pen is disabled or not yet bound. Only the SPI
 * thread sends a report. A new event service must never inherit a stroke. */
UINT64 dagu_hid_pen_service(void);
BOOL dagu_hid_pen_attached(UINT64 service);
INT32 dagu_hid_pen_send(UINT64 service, const UINT8 *report, UINT32 length);

/* Reports whose submitReport() failed since boot; published by the runtime as touch.report_err. */
UINT32 dagu_hid_touch_report_errors(void);

/* iPadOS waits for the event driver. macOS reports local readiness of the IOHIDDevice
 * only, since an external DriverKit consumer need not publish an event-driver child. */
BOOL dagu_hid_ready(void);

/* The started digitizer service, the registry anchor of the usage-pair guard (DaguTouchProbe.cpp), or nullptr. */
IOService *dagu_hid_device(void);

/* Physical keys use Consumer Report ID 2. The macOS volume chord emits the two fixed keyboard commands
 * in DaguMacButtons.h via Report ID 1. Never call from an interrupt. Returns the IOReturn of the transfer. */
INT32 dagu_hid_button_send(UINT32 mask);

/* ---- the runtime thread ---- */

/* Starts the kernel thread that owns the SPI controller and the HX83121A. Idempotent; returns false only when the
 * thread could not be created. */
BOOL dagu_touch_runtime_start(void);

#ifdef __cplusplus
}
#endif
#endif /* DAGU_HID_INPUT_H */
