# Wi-Fi PCIe0/QCA6390 probe + ath11k static runtime merge
DEPS         := Common Qcom
CUSTOM_BUILD := $(PYTHON) $(DEVICE)/scripts/dagu/dagu-wifi.py
EXTRA_DEPS   := $(DEVICE)/scripts/dagu/dagu-wifi.py $(DEVICE)/package/drivers/Wifi/build.mk
ifeq ($(UNIXNU_XNU_TARGET),macosx)
# The optional archive can be added or removed between stages without touching a .cpp.
.PHONY: dagu-refresh-wifi
EXTRA_DEPS += dagu-refresh-wifi
endif
include $(BUILD_MODULE)
