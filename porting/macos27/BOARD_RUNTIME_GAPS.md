> 历史记录，保留当时的错误和判断。当前配置与验证结果请看 [移植进度](README.md)。

# dagu macOS 27.3 — Stage 2 后剩余 board/runtime 缺口

> 更新：single-APFS 的 193-patch 静态 rebase 已在 Stage 3 落地（见 `STORAGE_REBASE.md`），但仍未编译/未验证；本节剩余 runtime 缺口仍有效。

新增的通用 arm64e 配置（commit 见 git log）：`CONFIG_XNU_BUILD_ARCHIVES=y` 与 `CONFIG_XNU_KERNEL_CHAINED_FIXUPS=y`，与官方 sheng macOS 27.3 和 pipa macOS 27.3 的 defconfig 一致。`CONFIG_XNU_SW_PAC=y` 已在上一提交添加。

## 还没有从 board 侧接入的东西

官方 `docs/porting/macos.md` 要求 `os_overrides.macos-...` 里有完整的 macOS `payload` / `runtime` / ADT 值。dagu 当前只有 kernel 部分，因此现在只能通过 config/tree/patch check；**不能**产生 macOS payload/boot.img。

| 缺失/待改 | 现状 | 需要做 |
|---|---|---|
| `payload.runtime` | dagu 完全没有这个表 | 接 `target=macos27`, `build=26C5035r`, `data_seed_tool=scripts/make-macos-data-seed.py`, `boot_shims`, `gpu_addon`, `data_gib` |
| `payload.runtime` 的设备工具 | dagu 无 `build-boot-runtime.py` 等价设备脚本；UniXNU 中心有通用 `scripts/build-boot-runtime.py`,`scripts/make-macos-data-seed.py` | 先按官方通用 runtime 试；audio/wifi/bt 的 macOS userspace 脚本需要 dagu 自写/从 pipa 改 |
| `payload.kernel_args` | 仍是 dagu iPadOS 17 名单 | 加 macOS 的 `sw-pac=canonical`,`sw-pac-rewrite=1`,`apfs-boot-shim=1`,`timebase-hz=24000000`,`vc-text=1` 等，并保留 dagu 设备参数；需防 1000 B 限制 |
| `payload.size_mib`/timeout/title | iPadOS 旧值 | macOS kernel collection、Data seed 和 addon 都更大；参考 pipa 224/sheng 256，需按 dagu boot 192 MiB 门限算 |
| `payload.adt.chip_id` | dagu 未设（iPad 17 profile） | macOS 27.3/26C5035r 的 Mac17,11 是 `0x1792`/chip_id 6050；还要按 dagu 的 owned_memory_size/out_of_ranges 校验 |
| `payload.adt.macos_identity` / owned memory | dagu 现有 iPadOS ADT | pipa macOS override 有 `macos_identity=True`; 不能盲抄 pipa 的 chip_id/UUID/内存范围 |
| print 用 adapter | 未查 | dagu display/SyhHook runtime 等需 macos 27 适配 |
| 单 APFS 存储 | Stage1 未纳入 `dagu-single-apfs-mount` | 与官方 macOS owner Data/SystemOS 多卷冲突，是最大的未解问题 |

## 官方 sheng board（只读参考）

已保存 `refs/UniXNU-sheng-board.toml`（GitHub API 抓取）与 `refs/UniXNU-sheng-macos-defconfig.txt`。其 macOS override 可作为字段清单，但**不能**直接抄它的 UFS/source storage/GPU/触摸驱动和地址。

官方 macOS 文档（clone 内 `docs/porting/macos.md`）特别提醒：数组字段（`kernel.archives`, `components.include`, `payload.kernel_args`）会整表替换而非合并。

## 下一步可选路线

1. 先试官方 `payload.runtime` 的通用 data seed 流程（Data 一个卷）是否可以直接套 dagu 的单 APFS root；不行则回到第 2 项。
2. 重做 dagu 单 APFS → macOS：研究 `native_owner_macos_data_prepare`、`native_owner_macos_volume_group` 与 dagu 的 `UfsDisk` 接口，把 `dagu-single-apfs-mount.patch` 的其余 hunk 适配到新代码。
3. 再移植 `PipaSwPac/PipaSwPacPatcher` package + `rewrite-arm64e-pac.py` 与 build.mk 接线；目前 xnu 的 weak import 还没有实际 emulator。
4. 才能谈 kernel 构建、prelink、payload、bootimg 与真机 fastboot boot。