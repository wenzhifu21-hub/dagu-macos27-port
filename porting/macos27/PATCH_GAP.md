> 历史记录，保留当时的错误和判断。当前配置与验证结果请看 [移植进度](README.md)。

# XNU patch gap（macOS 27.3 vs dagu 当前 iPadOS 17.7.11）

- pipa 参考仓：`patches/xnu-12377/`，14 个 patch + series，目标是 xnu-12377.121.6 (macOS 27.3 / arm64e)。
- dagu 当前：`patches/xnu/series` 面向 xnu-10063.141.1 (iPadOS 17.7.11 / arm64)。
- dagu 没有 xnu-12377 的任何文件；直接套用 dagu 的 xnu 补丁不能得到 macOS 27。

## 需要拉的公共层（不在设备仓）

pipa series 注释说它依赖 `arch:patches/xnu/series` 和 `os:patches/xnu/series` 里的：native-pac-keys、native-pac-arm64-user-jop、native-4k-shared-region-slide、arm64e-threaded-starts 等。这些在 official UniXNU 的 xnu-12377 树里，不在本地设备树中。下一步要拉 official UniXNU + xnu-12377 依赖后再验证。

## pipa 设备层补丁（15 项，含 series）

- 01-sw-pac-config-and-keys.patch
- 02-sw-pac-canonical-pointers.patch
- 03-sw-pac-sleh-synchronous.patch
- 04-macos-4k-512g-user-va.patch
- 05-macos-lockdown-mode-state-public.patch
- 06-smp-clean-cpu-ttep.patch
- 07-trace-gpubundles-open-cs.patch
- 08-decmpfs-swpac-verify-clean.patch
- 09-swpac-skip-vmtc-revalidate.patch
- 10-arm64e-iokit-kactive-ptmf.patch
- 11-iodmacommand-dma-noncoherent.patch
- 12-gpu-addon-verify-recreate.patch
- 13-pipa-edge-prime-cpu.patch（pipa 设备专用，不能照搬）
- 14-macos-addon-daemons.patch

## dagu 当前的设备层补丁（需迁移/重基准）

`dagu-board-bsd-init.patch`、`dagu-build-driverkit-headers.patch`、`dagu-display-video-physical.patch`、`dagu-log-kprintf-panic.patch`、`dagu-premodload-lock-order.patch`、`dagu-rtclock-microtime-19m2.patch`、`dagu-single-apfs-mount.patch`、`dagu-syshook-mount.patch`、`dagu-union-readdir-eof.patch`、`usb-console/*`，以及 9 个 `patches/dagu-display-*.patch` / `dagu-gpu-metal-*.patch`。

结论：不是复制 14 个文件就能完；要做 **xnu-12377 基础树 + 重新落 dagu 设备补丁 + 移植 pipa 的 SW-PAC arm64e 补丁**。任何 patch 应用顺序/上下文冲突都需要在后续 build host 上逐个验证。
