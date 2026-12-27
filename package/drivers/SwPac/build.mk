# Software PAC (Tier 2 trap-once patcher + Tier 3 EL0/EL1 emulator) for SM8250
# ARMv8.2-A under the xnu-12377 arm64e profile. Sources are pipa's PipaSwPac/PipaSwPacPatcher.
# Host tests: tests/SwPacTests.c and tests/SwPacPatcherTests.c (not part of the kernel archive).
DEPS    := Common
INCS    := $(TREE)/.cache/xnu-work/osfmk $(TREE)/.cache/xnu-work/pexpert
SRCS    := PipaSwPacPatcher.cpp DaguSwPacBootstrap.cpp DaguVerifiedBlockStub.cpp DaguWeakProviderStubs.cpp
STAGE_SRCS := PipaSwPac.cpp
# Only the public ABI symbols are guaranteed to stay exported; add the other pipa_swpac_*
# telemetry variables only when the runtime gate is being validated on a real boot.
EXPORTS := pipa_swpac_probe pipa_swpac_handle_sleh pipa_swpac_handle_sleh_ctx pipa_swpac_sign_user_ptr pipa_swpac_patcher_init pipa_swpac_patcher_is_enabled pipa_swpac_try_patch dagu_swpac_probe_and_init native_verified_block_manifest_sha384

# kernel.py exports the selected defconfig as XNU_* (y=1, n=0). A missing
# setting must never quietly substitute bootstrap symbols for real providers.
_DISPLAY_PROVIDERS := native_legacy_panel_off native_legacy_formats native_legacy_direct_snapshot \
                      dagu_hid_button_send dagu_touch_probe dagu_sensors_handle_command dagu_sensors_probe
ifeq ($(XNU_NATIVE_LEGACY_DISPLAY),0)
ifneq ($(filter %/libTouch.a %/libSensors.a,$(XNU_EXTRA_LD_ARCHIVES)),)
$(error Display-free candidate must also omit Touch and Sensors)
endif
FLAGS_DaguWeakProviderStubs := -DDAGU_DISPLAY_BOOTSTRAP=1
EXPORTS += $(_DISPLAY_PROVIDERS)
else
FORBID_DEFINED := $(_DISPLAY_PROVIDERS)
ifeq ($(XNU_NATIVE_LEGACY_DISPLAY),1)
OVERLAP_WITH := Display Touch Sensors
endif
endif

# Both passes share OBJ_ROOT. GNU make does not track command-line flags.
.PHONY: dagu-refresh-providers
$(OBJ_ROOT)/SwPac/DaguWeakProviderStubs.o: dagu-refresh-providers
include $(BUILD_MODULE)
