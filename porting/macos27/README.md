# dagu（小米平板 5 Pro 12.4）macOS 27.3 移植工作区

**状态（2026-12-25 夜）：静态配置/补丁层过门，尚未编译、尚未生成 boot.img、未在真机启动。**

当前工作分支：`macos27-wip`。官方框架 clone 在 `../../work/UniXNU`（`ccd2dc1`，23 个 submodule 已填充）。
基线设备仓：`hysonli1/UniXNU-dagu` @ `e72f60627ea8`（iPadOS 17.7.11）。

## 已完成（静态）

- `board.toml`：注册 `macos-27.3-26C5035r` → `dagu_macos_defconfig`；overrides 里给出 macOS 的 config fragment、patch 顺序。
- `configs/dagu_macos_defconfig`：以 dagu 原 defconfig 为底，接 `os:configs/macos.config`；加 `CONFIG_XNU_SW_PAC=y`、`CONFIG_XNU_BUILD_ARCHIVES=y`、`CONFIG_XNU_KERNEL_CHAINED_FIXUPS=y`；把 `libSwPac.a` 加入 EXTRA_LD_ARCHIVES。
- `patches/xnu-12377/`：193-patch 队列（98 官方 arch + 2 本地 SM8250 SoC + 77 官方 macOS OS + 1 dagu Stage-1 合并设备补丁 + 14 pipa SW-PAC + 1 dagu single-APFS Stage-3 存储补丁）。
- `package/drivers/SwPac/`：pipa 的 PipaSwPac/PipaSwPacPatcher 运行时源文件、build.mk、host tests。
- `scripts/dagu/rewrite-arm64e-pac.py` + test：Tier-1 静态 PAC 重写脚本。
- `DaguBoardInit.cpp`：`dagu_board_init_run_bsd()` 里 weak import 调 `pipa_swpac_patcher_init()` 和 `pipa_swpac_probe()`。

## 文件

| 文件 | 内容 |
|---|---|
| [README.md](README.md) | 本状态（节） |
| [CONFIG_DELTA.md](CONFIG_DELTA.md) | pipa vs dagu defconfig 的 M1 差异 |
| [NEXT_STEPS.md](NEXT_STEPS.md) | 初始计划（部分已完成） |
| [M2_OFFICIAL_PROFILE_NOTES.md](M2_OFFICIAL_PROFILE_NOTES.md) | 官方 macOS 27.3 profile 事实 |
| [XNU_12377_REBASE.md](XNU_12377_REBASE.md) | Stage-1 队列/跳过项/验证 |
| [SWPAC_STAGE2.md](SWPAC_STAGE2.md) | 14 个 SW-PAC xnu 补丁接入 |
| [SWPAC_RUNTIME_PORT.md](SWPAC_RUNTIME_PORT.md) | pipa SW-PAC 运行时移植和风险 |
| [STORAGE_REBASE.md](STORAGE_REBASE.md) | single-APFS 存储的 Stage-3 rebase，仍未真机验证 |
| [BOARD_RUNTIME_GAPS.md](BOARD_RUNTIME_GAPS.md) | payload/runtime/ADT 等剩余缺口 |

## 已过验证（宿主机，无 Xcode）

- `python -X utf8 porting/macos27/check_macos_static.py` → PASS（193 patch/顺序/关键 config/SwPac 接线/UTF-8）；

- `unixnu defconfig --os macos-27 dagu_macos_defconfig` → exit 0；生成 `.config` 含 SW_PAC 等；
- `unixnu status --os macos-27` → exit 0，193 个 patch；
- `unixnu release --check --no-deps --os macos-27` → exit 0，`check done: 193 patches`；
- `unixnu tree --os macos-27`（Windows host-only wrapper）→ exit 0；
- 从 xnu ac9718 干净副本按 193-patch plan 全量应用成功；规范化换行后 6124/6124 文件哈希等于手工 rebase 树；
- `scripts/dagu/check-modules.py --device .` PASS（20 模块/25 脚本）；
- `scripts/dagu/test-rewrite-arm64e-pac.py`：14/15，一项为 Windows temp 写权限错误。

## 未完成 / 不得宣称

- 没有编译过 C/C++、没有跑过 xnu make、没有生成 libSwPac.a、kernel.macho、payload.img、boot.img。
- payload.runtime、macOS kernel_args/ADT 字段、data seed 和 macOS userdata 三窗口尚未接入。
- single-APFS 的 macOS owner 卷流程没有验证，可能编译不过或 boot 失败。
- 没有在设备上操作（读 fastboot 与备份之外没有写分区）。**不要刷 boot 分区**；首次测试只能 `fastboot boot` 验证后再说。

## 铁律

- 不修改官方 UniXNU 跟踪文件；不改 Android userdata；没用户许可不 push。
- 不要将 pipa 的 UUID、memory map、vendor 文件照抄进 dagu。
- 所有 macOS 操作都要带 `--os macos-27`。