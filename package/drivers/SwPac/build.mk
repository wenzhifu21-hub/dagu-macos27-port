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
include $(BUILD_MODULE)