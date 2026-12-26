# Bluetooth QCA6390 UART/IRQ/Skywalk + embedded TLV/NVM firmware blobs
DEPS := Common Qcom
INCS := core/Common/mmio soc/Qcom

_BT_FW_CPP := $(OBJ_ROOT)/Bluetooth/DaguBtFirmwareBlob.cpp
$(_BT_FW_CPP): $(wildcard $(DEVICE)/package/drivers/Bluetooth/firmware/*)
	@echo "  GEN   [Bluetooth] DaguBtFirmwareBlob.cpp"
	@$(DAGU_CC) --device "$(DEVICE)" gen-bt-fw --out "$@"

SRCS    := DaguBtProbe.cpp DaguBtIrqTransport.cpp DaguBtSkywalk.cpp $(_BT_FW_CPP)
# xnu-12377: BSD_BUILD selects the concrete struct mbuf* typedef; without it mbuf_t is
# struct __mbuf* and its inline m_add_hdr_crumb_* helpers no longer accept kctl mbuf_t.
FLAGS_DaguBtSkywalk := -DBSD_BUILD=1
EXPORTS := dagu_bt_probe_init dagu_bt_handle_command dagu_bt_firmware_present
include $(BUILD_MODULE)
