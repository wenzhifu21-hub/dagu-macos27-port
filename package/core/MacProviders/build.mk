# Link-time providers for the two macOS passes. The iPadOS build has no
# libMacProviders.a in its force-load list and must keep its original owners.
ifneq ($(filter %/libMacProviders.a,$(XNU_EXTRA_LD_ARCHIVES)),)
DEPS    := Common
SRCS    := DaguWeakProviderStubs.cpp
EXPORTS := native_external_display_active sheng_system_sleeping native_exit_trace \
           arm64_platform_idle_enter_hook arm64_platform_idle_resume_hook \
           native_aks_call_detail native_aks_per_user_not_found native_aks_soft_screen_lock
EXPECT_SLOTS := 0

_DISPLAY_PROVIDERS := native_legacy_panel_off native_legacy_formats native_legacy_direct_snapshot \
                      dagu_hid_button_send dagu_touch_probe dagu_sensors_handle_command dagu_sensors_probe
ifeq ($(XNU_NATIVE_LEGACY_DISPLAY),0)
ifneq ($(filter %/libTouch.a %/libSensors.a,$(XNU_EXTRA_LD_ARCHIVES)),)
$(error Display-free candidate must also omit Touch and Sensors)
endif
FLAGS_DaguWeakProviderStubs := -DDAGU_DISPLAY_BOOTSTRAP=1
EXPORTS += $(_DISPLAY_PROVIDERS)
else ifeq ($(XNU_NATIVE_LEGACY_DISPLAY),1)
FORBID_DEFINED := $(_DISPLAY_PROVIDERS)
OVERLAP_WITH := Display Touch Sensors
else
$(error MacProviders needs XNU_NATIVE_LEGACY_DISPLAY set to 0 or 1)
endif

# The two passes reuse an object directory. Make does not track flag changes.
.PHONY: dagu-refresh-providers
$(OBJ_ROOT)/MacProviders/DaguWeakProviderStubs.o: dagu-refresh-providers
include $(BUILD_MODULE)
endif
