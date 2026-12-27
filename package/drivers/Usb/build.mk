# USB CDC debug console + usbmux + host marker
DEPS := Common Qcom Board
INCS := core/Common/init core/Board soc/Qcom soc/Qcom/rpmh core/Common/mmio

# The archive name is the defconfig contract: CONFIG_XNU_EXTRA_LD_ARCHIVES force-loads
# {tree}/build/dagu/libUsb.a (the module directory used to be UsbDagu/build.mk -> libUsbDagu.a).
ARCHIVE := $(OUT_DIR)/libUsb.a

FLAGS := -Wno-c99-designator -Wno-reorder-init-list -Wno-deprecated-declarations \
         -Wno-deprecated-volatile -Wno-unused-function \
         -fno-sanitize=signed-integer-overflow -mgeneral-regs-only

STRIP_SRCS := DaguUsbCdc.cpp
EXPORTS    := dagu_usb_debug_probe
ifeq ($(UNIXNU_XNU_TARGET),macosx)
# CDC summaries or an explicitly selected, exclusive read-only root link. No usbmux traffic or host marker classes.
DEFINES += DAGU_MACOS_USB_CDC=1
EXPORTS += dagu_usb_macos_read_only_v1 dagu_usb_root_read_pages
STRINGS := DAGU_USB_MACOS_READ_ONLY_V1
EXPECT_SLOTS := 0
FORBID_IMPORTS := dagu_cmd_dispatch dagu_board_cmds_register_all msgbufp \
                  dagu_cat dagu_read_user proc_find psignal sock_socket sock_connect \
                  PE_current_console dagu_usb_host_marker_publish dagu_usb_host_marker_resync
else
STRIP_SRCS += DaguUsbMux.cpp
CTOR_SRCS  := DaguUsbHostMarker.cpp
endif
include $(BUILD_MODULE)

# Both profiles use the same object path. A target switch can leave a newer
# console object from the other profile even though every source is unchanged.
.PHONY: dagu-usb-recheck-profile
dagu-usb-recheck-profile:
$(OBJ_ROOT)/Usb/DaguUsbCdc.o: dagu-usb-recheck-profile
