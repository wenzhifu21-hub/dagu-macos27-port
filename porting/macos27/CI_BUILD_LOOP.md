# dagu macOS 27.3 — GitHub Actions build loop (2026-12-26)

Private repo: `wenzhifu21-hub/dagu-macos27-port`（token 通过 git credential 使用，不写进仓库）。
工作流 `.github/workflows/macos27-build.yml`（被 .gitignore 忽略的 .github 用 `git add -f` 加入）。
x64 runner `macos-26-intel` 可用；`macos-latest`(arm64) 容量受限，排队 15 分钟被取消（annotation: 'not acquired by Runner of type hosted' + 'capacity constraints for macOS arm64 runners'）。

## runner 环境

macOS 26.7.3 (25G342), Xcode 26.6, iOS SDK 26.5, macOS SDK 26.5, clang 21.0, Python 3.15.3（sys python3），make 3.81，ninja/cmake/unifdef 有；lzfse 不在 PATH。3 CPU / 8 GiB RAM / ~96 GiB 可用。

## 步骤已真实跑通

1. Checkout `device` @ main (private), official UniXNU @ ccd2dc1 + submodules, uefi-dagu main。
2. defconfig macos-27 → dagu_macos_defconfig；`unixnu fetch`；`unixnu ipsw info/fetch`（range 取 26C5035r kernelcache 等）。
3. `unixnu build kernel --os macos-27`：
   - 193 个补丁成功应用（prepare XNU ac9718）
   - 第一次 bootstrap compile/link：产生编译记录；链接失败于我们所有 archives 还没构建（属预期 bootstrap 的两遍机制）
   - `build_archives`：build-corecrypto-14 (x2)、component ArmDTPlatform/ArmCpu/SoftwareAES、build-software-aes-bindings、RamBlock、build-libpthread-kernel、AppleKeyStoreState 均成功
   - 到 `dagu/dagu-gop-display.py --with-presenter` 因 `kernel candidate not found; pass --candidate .../kernel/kernel.macho` 失败 → 因为 bootstrap link 失败没有 candidate，这是当前 blocker。

## 已做的真实构建修复

- 起初失败：`NativeVirtioBlock currently requires the qualified NativeAES/original-storage prelink baseline` → 开启 `CONFIG_XNU_NATIVE_AES=y`（dagu 已有 SoftwareAES 归档与 SOURCE_CORECRYPTO14=y/prelinked，所以通过）。
- 之后 NativeVirtioBlock.cpp 编译报旧 API：`kma_flags_t` / `KMA_KOBJECT` / `KMA_DATA` / `vm_map_protect` / `kmem_free`（这些在 xnu-12377 的内部 header `vm_kern_xnu.h`、`vm_map_internal.h` 里，有 XNU_KERNEL_PRIVATE guard）。
- commit 8ee1629：macOS 暂时 opt-out 掉 NativeVirtioBlock/VerifiedRoot（components.include、kernel.archives 完整列表 override、去掉 embedded_components.VerifiedRoot、defconfig 关 VIRTIO_BLOCK/VERIFIED_ROOT_PROBE 与 archive key）。但这导致 macOS owner helper 仍引用 `native_verified_block_*` undefined（见 run 51886610023 的 link 日志），只是 bootstrap link 的 expected unresolved 中；后续 normal link 也会缺。需回归处理。

## 当前未解（下一步）

1. **bootstrap → anchor-builder 的循环**：bootstrap link 因 archive 符号未构建而失败，拿不到 `kernel.macho`；但 `dagu-gop-display.py` 需要 candidate 验证 21H461 锚点。需要方案：临时 stub 让 bootstrap link 成功 / 临时移除 GopFramebuffer 与 NativeLegacyDisplay 产生 candidate 再回补 / 让 gop 脚本改为用 compile records（需要审计）。
2. 不能长期关 VerifiedRoot：macOS owner code 仍有 `native_verified_block_manifest_sha384`、`native_verified_block_root_authorized`、`native_verified_block_volume_device` 等引用；要么补回 VerifiedRoot archive 并让它可构建，要么把 macOS owner 的这些 call path 用 XNU_DAGU_SINGLE_APFS 包掉（与 single APFS 设计一致，但要逐点审）。
3. `NativeVirtioBlock` 的 5 个 12377 API 错误如要恢复原路径要加 `XNU_KERNEL_PRIVATE` 并 include vm_kern_xnu.h / vm_map_internal.h 后重试编译。
4. `payload.runtime`、kernel_args、ADT 等 board runtime 仍未接。

最新 build run: 51886610023 (failure); commit 8ee1629 / main。