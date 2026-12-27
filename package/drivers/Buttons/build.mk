# Physical volume/power keys
DEPS    := Common
SRCS    := DaguButtonsRuntime.cpp DaguButtonsProbe.cpp
ifeq ($(UNIXNU_XNU_TARGET),macosx)
DEFINES += DAGU_MACOS_BUTTONS=1
endif
EXPORTS := dagu_buttons_probe dagu_buttons_runtime_start
include $(BUILD_MODULE)
