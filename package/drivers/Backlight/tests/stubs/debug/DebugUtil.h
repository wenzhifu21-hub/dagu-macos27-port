/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#pragma once
#ifdef KERNEL
#error Host-only backlight test stub
#endif
#include "types.h"
template<typename... T> static VOID backlightTestLog(T...) {}
#define LOG_DEBUG(tag, sub, ...) backlightTestLog(__VA_ARGS__)
#define LOG_INFO(tag, sub, ...) backlightTestLog(__VA_ARGS__)
#define LOG_WARN(tag, sub, ...) backlightTestLog(__VA_ARGS__)
#define LOG_ERROR(tag, sub, ...) backlightTestLog(__VA_ARGS__)
