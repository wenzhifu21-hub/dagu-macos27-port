> 历史记录，保留当时的错误和判断。当前配置与验证结果请看 [移植进度](README.md)。

# dagu macOS 27.3 — Stage 3：single-APFS 存储补丁 xnu-12377 rebase（静态）

在 192-patch Stage-2 树上，将 `patches/xnu/dagu-single-apfs-mount.patch` 的 3 个文件、`kern_exec.c` 两个 reject 和 macOS 新 owner Data 路径重新对齐。结果作为 `patches/xnu-12377/dagu-macos27-storage-stage3.patch` 追加到 `storage-series`。

## 采取的最小适配

- `native_owner_cache_prepare()` 顶部按原意重新插入 `XNU_DAGU_SINGLE_APFS` 早退分支（跳过 SystemOS mount，设置 dyld no-ignition bit），与上一补丁已加的函数尾 `#endif` 拼合；
- `load_init_program()` 的 Data mount 外条件改为 `XNU_OWNER_DATA_MOUNT || XNU_DAGU_SINGLE_APFS`；
- **新增**：给 `native_owner_macos_data_prepare()` 开头加 `XNU_DAGU_SINGLE_APFS` 分支——用 dagu 的 `native_ufs_volume_device("AUTO", ...)` 选同一容器的 Data 卷（原代码 macOS 版只有 RAM block/mdev 路径）；
- 其余 bsd_init、iokit/IOKitBSDInit 与 kern_exec 的 hunk 照原补丁应用到新行号。

## 验证

- `unixnu status --os macos-27` → 193 个 patch；`release --check` 成功；
- 从 xnu ac9718 干净副本按 193-patch plan 全量应用成功；与手工 rebase 的 `xnu-storage-test` 按换行规范化后 6124/6124 文件哈希一致；
- 曾抓到 PowerShell 管道重写存储 patch 时把 UTF-8 注释字变成 U+FFFD 的问题，已改用 Python `subprocess` 直接以二进制重写 patch（替换字符 0）；

## 还不能宣称可启动

1. 只做静态应用，未编译。`native_owner_macos_data_prepare()` 之后还会调用 `native_owner_macos_volume_group/hardware_volume/vm_volume/cryptex_view/app_cryptex/gpu_addon/addon_sbin/boot_shims/materialize_library_apple` 等官方 macOS 多窗口逻辑；dagu 只有单个 APFS container + merged SystemOS，这些函数会不会失败/需要跳过，未验证。
2. 没有接 `payload.runtime` 的 Data seed 生成与 3-window userdata；因此当前并不存在完整 macOS 存储链。
3. `XNU_OWNER_DATA_VOLUME_UUID="AUTO"` 是 dagu iPadOS 单容器选择器，macOS `native_owner_macos_data_prepare` 中是否别处也假设固定 UUID，未查完。
4. 因此此 Stage-3 patch 只能当作“编译前补丁完备”的候选，不是已验证方案。