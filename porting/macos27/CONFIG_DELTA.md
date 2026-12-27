> 历史记录，保留当时的错误和判断。当前配置与验证结果请看 [移植进度](README.md)。

# dagu macOS 27.3 与 pipa macOS 27.3 的 defconfig 差异

- pipa 参考：`DevEslam1/UniXNU-pipa-macos27` @ `5b8a73fbfd2b` 的 `configs/pipa_macos_defconfig`（56 个键）
- dagu 现状：`configs/dagu_defconfig`（15915 bytes，27 个键）
- 共同键：22；值不同：8；pipa 独有：34；dagu 独有：5

**不能直接复制使用。** pipa 的 `CONFIG_XNU_PIPA_*` / `CONFIG_XNU_NATIVE_ADRENO*` 等依赖 pipa 的代码结构，dagu 已有另一套模块与构建链；要按功能等价映射，而不是改名字。

## 值不同的共享键

| 键 | pipa | dagu |
|---|---|---|
| CONFIG_XNU_SHENG_PMGR | y | n |
| CONFIG_XNU_NATIVE_UFS_ARCHIVE | "{tree}/build/pipa-ufs/libPipaUfs.a" | "{tree}/build/dagu/libUfsDisk.a" |
| CONFIG_XNU_VERIFIED_ROOT_PROBE | n | y |
| CONFIG_XNU_OWNER_DATA_MOUNT | y | n |
| CONFIG_XNU_OWNER_UNION_SYSTEMOS | y | n |
| CONFIG_XNU_OWNER_DATA_VOLUME_UUID | "E730F698-2695-498F-955A-1AE2B6AEE7ED" | "AUTO" |
| CONFIG_XNU_CRYPTO_BOOTSTRAP | "source" | "prelinked" |
| CONFIG_XNU_EXTRA_LD_ARCHIVES | "{tree}/build/link-stubs/libLinkStubs.a {tree}/build/verified-root-key/libVerifiedRootKey.a -Wl,-force_load,{tree}/build/pipa-ath11k-wifi/libPipaAth11kWifi.a" | "-Wl,-force_load,{tree}/build/dagu/libCommon.a -Wl,-force_load,{tree}/build/dagu/libSysHook.a -Wl,-force_load,{tree}/build/dagu/libQcom.a -Wl,-force_load,{tree}/build/dagu/libBoard.a -Wl,-force_load,{tree}/build/dagu/libPower.a -Wl,-force_load,{tree}/build/dagu/libPerformance.a -Wl,-force_load,{tree |

## pipa 独有（34 个）

- CONFIG_XNU_BUILD_ARCHIVES
- CONFIG_XNU_NATIVE_AES
- CONFIG_XNU_TRUST_CACHE_RUNTIME
- CONFIG_XNU_NATIVE_CS_HASH_CACHE
- CONFIG_XNU_NATIVE_ARCH_TIMER
- CONFIG_XNU_NATIVE_PAN
- CONFIG_XNU_KERNEL_CHAINED_FIXUPS
- CONFIG_XNU_SW_PAC
- CONFIG_XNU_SOURCE_STORAGE_TABLES
- CONFIG_XNU_OWNER_CACHE_VOLUME_UUID
- CONFIG_XNU_VERIFIED_ROOT_ARCHIVE
- CONFIG_XNU_BOOT_PROGRESS
- CONFIG_XNU_BOOT_PROGRESS_STANDALONE
- CONFIG_XNU_NATIVE_MOBILE_DISPLAY
- CONFIG_XNU_NATIVE_ADRENO
- CONFIG_XNU_NATIVE_ADRENO_ARCHIVE
- CONFIG_XNU_PIPA_WIFI
- CONFIG_XNU_PIPA_ATH11K_ARCHIVE
- CONFIG_XNU_PIPA_BACKLIGHT
- CONFIG_XNU_PIPA_BLUETOOTH
- CONFIG_XNU_PIPA_AUDIO
- CONFIG_XNU_PIPA_USB_HOST
- CONFIG_XNU_PIPA_THERMAL
- CONFIG_XNU_PIPA_WCD9380
- CONFIG_XNU_PIPA_SENSORS_SLEEP
- CONFIG_XNU_PIPA_USBC
- CONFIG_XNU_PIPA_FASTCHARGE
- CONFIG_XNU_PIPA_KEYBOARD
- CONFIG_XNU_PIPA_PEN_CHARGER
- CONFIG_XNU_PIPA_VENUS
- CONFIG_XNU_PIPA_DISPLAY
- CONFIG_XNU_PIPA_DP
- CONFIG_XNU_PIPA_CAMERA
- CONFIG_XNU_ARMVIRT_PLATFORM

## dagu 独有（5 个）

- CONFIG_XNU_SOURCE_MOCKFS
- CONFIG_XNU_DAGU_SINGLE_APFS
- CONFIG_XNU_EXTRA_CFLAGS
- CONFIG_XNU_NATIVE_VIRTIO_BLOCK_ARCHIVE
- CONFIG_XNU_NATIVE_VIRTIO_BLOCK

## 解读

- macOS 27.3 需要的 arm64e 基础：`CONFIG_XNU_SW_PAC`、`CONFIG_XNU_KERNEL_CHAINED_FIXUPS` 在 dagu 当前 defconfig 中完全不存在。
- pipa 的 20 多个 `CONFIG_XNU_PIPA_*` 是它自己的驱动开关；dagu 的对应实现已改用 `package/drivers/...` 和 `libXxx.a`，**必须逐模块重接**。
- dagu 的 `CONFIG_XNU_DAGU_SINGLE_APFS`（单容器）与 pipa 的 `OWNER_DATA_MOUNT` / `OWNER_UNION_SYSTEMOS` 是不同的 APFS 根方案；先不要盲目打开 macOS 所需的 owner chain，需确认和现有 UfsDisk 单容器方案兼容。
- `CONFIG_XNU_CRYPTO_BOOTSTRAP`：pipa macOS 用 `source`，dagu 目前是 `prelinked`。这条是启动链大改确认点。
- 目前工作树没有任何 macOS profile 可构建；本轮只是差异清单。