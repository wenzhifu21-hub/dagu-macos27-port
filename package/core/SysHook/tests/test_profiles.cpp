/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Link the same test against each policy. No IOKit or XNU headers needed. */
#include "SysHookGpu.h"
#include "profiles/SysHookProfile.h"
#include <cstdio>
#include <cstring>

#define CHECK(expr) do { if (!(expr)) { std::printf("FAIL line %u: %s\n", (unsigned)__LINE__, #expr); return 1; } } while (0)

namespace {
struct TestService {
    unsigned properties = 0;
    bool invalid = false;
    void setProperty(const CHAR8 *key, const CHAR8 *value)
    {
        if (!value || !*value) invalid = true;
        else if (!std::strcmp(key, "MetalPluginName") && !std::strcmp(value, "NativeAdrenoMetal"))
            properties |= 1;
        else if (!std::strcmp(key, "MetalPluginClassName") && !std::strcmp(value, "NativeAdrenoMetalDevice"))
            properties |= 2;
        else if (!std::strcmp(key, "NativeSandboxGrantProcess") && std::strstr(value, "SpringBoard"))
            properties |= 4;
        else invalid = true;
    }
};

unsigned callbacks;

BOOL enable(const CHAR8 *, UINT32 *value)
{
    ++callbacks;
    *value = 1;
    return TRUE;
}

INT32 readManifest(VOID *, const CHAR8 *, CHAR8 *buf, UINTN cap, UINTN *len)
{
    ++callbacks;
    const CHAR8 stale[] = "# SYSHOOK-MANIFEST v1\n"
        "audio.hal\t-\t/private/var/ngpu/audio\t/System/Library/Audio\t/keeper\t/probe\n";
    if (cap < sizeof(stale)) return -1;
    std::memcpy(buf, stale, sizeof(stale));
    *len = sizeof(stale) - 1;
    return 0;
}

VOID mount(VOID *, UINT64, const CHAR8 *, UINTN, const CHAR8 *, UINTN,
           const CHAR8 *, const CHAR8 *, INT32 *, INT32 *)
{
    ++callbacks;
}
} // namespace

int main(int argc, char **argv)
{
    const SysHookProfile *profile = SysHookProfileActive();
    CHECK(argc == 2 && profile && !std::strcmp(profile->id, argv[1]));
    const bool macos = !std::strcmp(argv[1], "macos-27.3-26C5035r");
    CHECK(macos || !std::strcmp(argv[1], "ipados-17.7.11-21H461"));
    CHECK(profile->allow_overlays == !macos);

    TestService auxiliary{}, accelerator{};
    dagu_syshook_publish_gpu_properties(&auxiliary, false);
    dagu_syshook_publish_gpu_properties(&accelerator, true);
    CHECK(!auxiliary.invalid && !accelerator.invalid);
    CHECK(auxiliary.properties == (macos ? 0u : 3u));
    CHECK(accelerator.properties == (macos ? 0u : 7u));

    if (macos) {
        CHECK(!profile->mounts && !profile->mount_count);
        CHECK(!dagu_syshook_gpu_metal_plugin_name() && !dagu_syshook_gpu_metal_plugin_class());
        for (UINTN role = 0; role < SYSHOOK_ROLE_COUNT; ++role)
            CHECK(!dagu_syshook_sandbox_clients((SysHookSandboxRole)role));
        SysHookKernelOps ops{};
        ops.read_file = readManifest;
        ops.union_mount = mount;
        ops.boot_arg_u32 = enable;
        CHECK(!std::strcmp(SysHookMountMode(), "disabled"));
        CHECK(!dagu_syshook_mount_all(nullptr, 0, &ops));
        CHECK(!callbacks && !SysHookMountRecordCount());
        CHAR8 buf[512] = {};
        CHECK(dagu_syshook_handle_command("syshook.status", buf, sizeof(buf)));
        CHECK(std::strstr(buf, "mode=disabled records=0"));
        CHECK(dagu_syshook_handle_command("syshook.sandbox", buf, sizeof(buf)));
        CHECK(std::strstr(buf, "gpu=-") && std::strstr(buf, "audio=-"));
    }
    std::printf("PASS: %s SysHook policy and GPU properties\n", profile->id);
    return 0;
}
