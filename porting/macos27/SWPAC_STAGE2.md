# dagu macOS 27.3 — Stage 2：接入 pipa xnu-12377 SW-PAC 补丁集

Commit `bbecb20`。在 Stage 1 的 178 个 patch 后，追加 pipa 的 14 个 xnu-12377 SW-PAC 补丁，并把 `CONFIG_XNU_SW_PAC=y` 写入 `configs/dagu_macos_defconfig`。

## 队列

```toml
patch_series = [
  "arch:patches/xnu/series",
  "device:patches/xnu-12377/soc-series",
  "os:patches/xnu/series",
  "device:patches/xnu-12377/series",
  "device:patches/xnu-12377/swpac-series",
]
```

`swpac-series` 按文件名从 `01-sw-pac-config-and-keys.patch` 到 `14-macos-addon-daemons.patch`，14 个文件均逐字复制自 `refs/UniXNU-pipa-macos27/.../patches/xnu-12377/`，包括 `13-pipa-edge-prime-cpu.patch`（同 SM8250-AC 8 核拓扑的调度补丁）与 `14-macos-addon-daemons.patch`。

## 验证

- `unixnu defconfig --os macos-27 dagu_macos_defconfig` → exit 0，生成的 `.config` 含 `CONFIG_XNU_SW_PAC=y`；
- `unixnu status --os macos-27` → 192 个 patch（98 arch + 2 local soc + 77 macOS + 1 stage-1 device + 14 SW-PAC）；
- `unixnu release --check --no-deps --os macos-27` → exit 0，`check done: 192 patches`；
- 从无水 xnu@ac9718 干净副本按新序列全量应用 192 个 patch → 全部成功；与逐 patch 的 Stage-2 测试树按换行规范化后 6124/6124 文件 SHA-256 一致。

## 仍未接入的 SW-PAC 实际运行部分

xnu 补丁打开 `HAS_SW_PAC`，通过弱导入调用：

- `pipa_swpac_handle_sleh_ctx()` / `pipa_swpac_handle_sleh()`（EL0/EL1 陷阱处理器）；
- `pipa_swpac_patcher_is_enabled()`（Tier 2 patcher）；
- `pipa_swpac_sign_user_ptr()`；

这些函数定义在 pipa 的 `package/PipaSwPac.cpp` / `PipaSwPacPatcher.cpp`。dagu 还没有这些 package 驱动，也没有 `rewrite-arm64e-pac.py`（Tier 1 静态重写）和它们需要的 build.mk/board 接线。**没有它们，192 个 patch 只能通过编译/静态验证，不能假定 SW-PAC 在真机可用。**

接下来要移植（按最小可跑集）：

1. `PipaSwPac.{cpp,h}`、`SwPacBoard.h` 的硬件常量（核对 dagu 可用项）；
2. `PipaSwPacPatcher.{cpp,h}`、`SwPacPatcherBoard.h`；
3. dagu 的 package 构建接入：新增 archive/force_load 并加入 `board.toml` 的 kernel archives；
4. `scripts/rewrite-arm64e-pac.py` 与测试、POST-link 调用点；
5. 对应 kernel_args：`sw-pac=canonical sw-pac-rewrite=1`（待确认）。

在此之前，Stage 2 只能称为“补丁和 config 层就绪”，不是可运行 SW-PAC。