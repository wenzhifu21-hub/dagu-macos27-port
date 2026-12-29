/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#ifndef DAGU_DIGITIZER_DESCRIPTOR_H
#define DAGU_DIGITIZER_DESCRIPTOR_H

/* Report 3: a ten-finger Touch Screen collection. Each finger carries Tip Switch, Touch Valid, Contact
 * Identifier, X and Y; the report ends with Contact Count. Touch Valid (0x47) is the finger confidence:
 * IOHIDEventDriver turns a finger transducer whose value is 0 into a hand (palm), which multi-finger and
 * system edge gestures ignore, so every finger, down or lifting, sends 1. Coordinates arrive normalised to
 * 0..32767 by dagu_hid_touch_send(). */
#define DAGU_FINGER_DESC \
    0x09, 0x22, 0xa1, 0x02,                                                             \
    0x09, 0x42, 0x15, 0x00, 0x25, 0x01, 0x75, 0x01, 0x95, 0x01, 0x81, 0x02,              \
    0x09, 0x47, 0x81, 0x02,                                                             \
    0x75, 0x06, 0x95, 0x01, 0x81, 0x03,                                                 \
    0x09, 0x51, 0x75, 0x08, 0x95, 0x01, 0x15, 0x00, 0x26, 0xff, 0x00, 0x81, 0x02,       \
    0x05, 0x01, 0x09, 0x30, 0x15, 0x00, 0x26, 0xff, 0x7f, 0x75, 0x10, 0x95, 0x01,       \
        0x81, 0x02,                                                                     \
    0x09, 0x31, 0x81, 0x02,                                                             \
    0x05, 0x0d,                                                                         \
    0xc0

#define DAGU_SCREEN_COLLECTION \
    0x05, 0x0d, 0x09, 0x04, 0xa1, 0x01, 0x85, 0x03, \
    DAGU_FINGER_DESC, DAGU_FINGER_DESC, DAGU_FINGER_DESC, DAGU_FINGER_DESC, DAGU_FINGER_DESC, \
    DAGU_FINGER_DESC, DAGU_FINGER_DESC, DAGU_FINGER_DESC, DAGU_FINGER_DESC, DAGU_FINGER_DESC, \
    0x09, 0x54, 0x75, 0x08, 0x95, 0x01, 0x15, 0x00, 0x26, 0xff, 0x00, 0x81, 0x02, \
    0xc0

#endif /* DAGU_DIGITIZER_DESCRIPTOR_H */
