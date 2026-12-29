# Unified Video module: IRIS2 HFI/codec/core + AppleD5500/VtParavirt services + PAS9 firmware
DEPS         := Common Qcom
CUSTOM_BUILD := $(PYTHON) $(DEVICE)/scripts/dagu/dagu-media-video.py
ifeq ($(UNIXNU_XNU_TARGET),macosx)
ifeq ($(XNU_NATIVE_LEGACY_DISPLAY),1)
CUSTOM_BUILD += --macos-surface linked
else ifeq ($(XNU_NATIVE_LEGACY_DISPLAY),0)
CUSTOM_BUILD += --macos-surface bootstrap
else
$(error Video needs XNU_NATIVE_LEGACY_DISPLAY set to 0 or 1)
endif
# Stage A and B can share the archive directory. Never leave bootstrap
# objects in a final image after the display configuration changes.
.PHONY: dagu-refresh-video
EXTRA_DEPS := dagu-refresh-video
endif
include $(BUILD_MODULE)
