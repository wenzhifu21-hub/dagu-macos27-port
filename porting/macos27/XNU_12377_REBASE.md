# dagu macOS 27.3 — xnu-12377 补丁队列第一版（Stage 1）

日期：2026-12-25。目标：在 dagu 的 iPadOS 17.7.11 仓库底座上启用官方 `macos-27.3-26C5035r` profile（XNU 12377.121.6，arm64e）。

## 已落地的选择

`board.toml` 的 `[os_overrides."macos-27.3-26C5035r".kernel]` 现在使用：

```toml
patch_series = [
  "arch:patches/xnu/series",
  "device:patches/xnu-12377/soc-series",
  "os:patches/xnu/series",
  "device:patches/xnu-12377/series",
]
```

这条队列在 2026-12-25 的宿主侧验证中解析为 **178 个 patch**：

- 官方 arm64e arch series：98；
- 本地 `soc-series`：2（pipa 的 `socs/sm8250/patches/xnu-12377`）；
- 官方 macOS 27.3 OS series：77；
- 本地 `series`：1（`dagu-macos27-device-stage1.patch`，合并后 11 个文件）。

## 为什么改 SoC 层

dagu feeds 钉死的 `FFT-infra/UniXNU-sm8250-common@166235ec` 只有旧 `patches/xnu/series` 的两个 xnu-10063 补丁（`native-smp-secondary.patch`、`native-smp-type-clusters.patch`）。
在官方 macOS 队列第 99 个 patch 处，`native-smp-secondary.patch` 在 `pexpert/pexpert/arm64/board_config.h:134` 失败。新版 xnu-12377 的 BCM2837 已给出 `MAX_CPUS 16`、`MAX_CPU_CLUSTERS 2`。
改用 pipa 自带、针对同一 xnu-12377 的 SM8250 SoC 两个补丁（顺序：`sheng-platform-power` → `native-smp-secondary`）后，队列继续通过。

这两个 patch 的来源：`refs/UniXNU-pipa-macos27/.../socs/sm8250/patches/xnu-12377/`。

## 为什么改成组合 patch

原 iPadOS 的 `device:patches/xnu/series` 一共 15 条，其中含 xnu-10063 专属的 DriverKit 头文件、XnuPrelink 补丁和旧版设备补丁。逐条在 xnu-12377 上试后：

| 原 patch | 结论 |
|---|---|
| dagu-display-video-physical.patch | 直接应用成功 |
| dagu-log-kprintf-panic.patch | 5 个 hunk 需改锚点，已 rebase |
| dagu-board-bsd-init.patch | 直接应用成功 |
| dagu-syshook-mount.patch | 直接应用成功 |
| usb-console/dagu-procdiag-export.patch | 直接应用成功 |
| usb-console/dagu-filecat-export.patch | 直接应用成功 |
| dagu-rtclock-microtime-19m2.patch | 直接应用成功 |
| dagu-build-driverkit-headers.patch | 跳过：xnu-12377 已含 DriverKit 头文件，补丁报 already exists |
| XnuPrelink 的 xnu-10063.141.1-security-init.patch / -sparse-index.patch | 跳过：旧 xnu 目标专用 |
| sheng-platform-power / zzz-boot-progress（旧 xnu 副本） | 跳过：由官方 macOS series / 本地 SoC 替代 |
| dagu-premodload-lock-order.patch | 跳过：官方 xnu-12377 已有 #69 native-modload-lock-order.patch；dag review 的 D1/D2 加固未纳入，待评估 |
| dagu-union-readdir-eof.patch | 跳过：它是 xnu-10063 backport，官方 xnu-12377 已有 #70 native-union-readdir-eof.patch |
| dagu-single-apfs-mount.patch | **尚未完成 rebase**：kern_exec.c 两个 hunk 因 macOS owner data 新路径冲突，见下 |

## 已重基准的 log-kprintf 细节

`dagu-log-kprintf-panic.patch` 在 xnu-12377 上有 5 个失败 hunk（`bsd_init.c` 1、`model_dep.c` 1、`debug.c` 3）。已改到新锚点：

- `bsd_init.c`：`DEBUG_BSDINIT` 由 0→1；上下文改为 xnu-12377 的 `HAS_UPSI_FAILURE_INJECTION` 附近；
- `model_dep.c`：`SavePanicInfo` 新增 `panic_initiator` 形参后，将 `gPanicBase == NULL` 早退插到函数体开头；
- `debug.c`：`DebuggerWithContext` 的 SOCD_TRACE 解析成多行、`panic_trap_to_debugger` 改为 `__mockable` 并新增 `panic_initiator`，`debugger_collect_diagnostics` 上下文亦有变化；分别按新锚点插入，并保留原有日志逻辑。

其余 hunk 原样并入。复合补丁已通过官方 `unixnu release --check --no-deps --os macos-27` 解析（178 个 patch）。

## 验证证据

- `unixnu defconfig --os macos-27 dagu_macos_defconfig` → exit 0；
- `unixnu tree --os macos-27`（Windows host-only wrapper）→ exit 0；
- `unixnu status --os macos-27` → exit 0，解析到 178 个 patch；
- `unixnu release --check --no-deps --os macos-27` → exit 0，结尾 `check done: 178 patches`；
- 重新从 `xnu@ac9718fb1af618d5ce8678d0dc6e8a58f252216f` 的干净副本按新 plan 应用 178 个 patch：全部成功；与 Stage-1 snapshot 相邻文件比较只有 3 个 log patch 文件的 LF→CRLF 差异，将行尾规范化后 6124/6124 文件哈希一致。

## 未完成和风险

1. **未编译、未出 boot.img、未真机启动**。本机是 Windows 且没有 Xcode/Linux XNU 工具链；`tree`/patch check 只是宿主静态验证。
2. `dagu-single-apfs-mount.patch` 没有纳入：xnu-12377 在 `load_init_program` 新增了 `XNU_TARGET_OS_OSX` 专用的 `native_owner_macos_data_prepare`，而 dagu 的 single APFS 是 iPadOS 单容器、`/private/var` 数据根的设计。要继续必须重设计 macOS 的 Data/SystemOS/App volume 流程，不能只改条件编译。
3. `dagu_macos_defconfig` 目前仍是 `dagu_defconfig` 的拷贝；SW-PAC、macOS 的 config fragment 组合（已接 `os:configs/macos.config`）以及 macOS 专属 kernel_args / ADT / runtime overrides 还没有完成。
4. 下一优先：判断 MacOS 存储方案（沿用官方 owner Data 多卷，还是把 single APFS 扩展到 macOS），以及重新应用 pipa 的软件 PAC/signature 补丁组。