# Layer 0.5 system-service hook (manifest union-mount + OS policy tables)
DEPS        := Common
PROBE_TYPES := cxx
IQUOTES     := core/Common
SRCS        := core/SysHookMount.cpp core/SysHookConsole.cpp
# kernel.py exports the selected userland target. The kernel deployment triple
# for macOS is still arm64e-apple-ios27.0 and cannot select the policy.
_SYSHOOK_OS := $(notdir $(patsubst %/profile.toml,%,$(UNIXNU_OS_PROFILE)))
_SYSHOOK_TREE := $(subst /, ,$(TREE))
ifeq ($(UNIXNU_XNU_TARGET),macosx)
ifneq ($(filter ipados-%,$(_SYSHOOK_OS))$(filter ipados-17.%,$(_SYSHOOK_TREE)),)
$(error SysHook: the iPadOS profile conflicts with UNIXNU_XNU_TARGET=macosx)
endif
SRCS        += profiles/SysHookProfileMacos.cpp
STRINGS     := macos-27.3-26C5035r
FORBID_IMPORTS := trust_cache_mut_rt trust_cache_rt_lock sysctl_register_oid
else
ifneq ($(filter macos-%,$(_SYSHOOK_OS))$(filter macos-27.%,$(_SYSHOOK_TREE)),)
$(error SysHook: the macOS profile requires UNIXNU_XNU_TARGET=macosx)
endif
SRCS        += core/DaguTrustCache.cpp profiles/SysHookProfileIpados17.cpp
STRINGS     := ipados-17.7.11-21H461
endif
# make does not track the target environment as a prerequisite. Repack the
# small archive even when an older profile object already exists on disk.
.PHONY: dagu-refresh-syshook
$(OUT_DIR)/libSysHook.a: dagu-refresh-syshook
EXPORTS     := dagu_syshook_mount_all dagu_syshook_handle_command dagu_syshook_sandbox_clients \
               dagu_syshook_gpu_metal_plugin_name dagu_syshook_gpu_metal_plugin_class dagu_syshook_get_mount_status \
               dagu_trust_cache_init SysHookProfileActive
include $(BUILD_MODULE)
