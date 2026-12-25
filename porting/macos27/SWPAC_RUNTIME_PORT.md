# dagu macOS 27.3 — Stage 3：SW-PAC 运行时移植（第一版）

目的：把 pipa 的 Tier 1（静态重写）、Tier 2（trap-once patcher）、Tier 3（EL0/EL1 trap emulator）接到 dagu。前两者只是 xnu patch 时，整个系统缺了 emulator 的实际实现。

## 已加入文件

- `package/drivers/SwPac/PipaSwPac.{cpp,h}`、`PipaSwPacPatcher.{cpp,h}`、`SwPacBoard.h`、`SwPacPatcherBoard.h`：逐字复制自 `refs/UniXNU-pipa-macos27/.../package/`；
- `package/drivers/SwPac/tests/SwPacTests.c`、`SwPacPatcherTests.c`：复制但当前构建不跑（需要 C11 宿主编译）；
- `package/drivers/SwPac/build.mk`：新增 archive 模块，DEPS=Common，INCS=osfmk+pexpert，EXPORTS 是 7 个入口：
  `pipa_swpac_probe`, `pipa_swpac_handle_sleh`, `pipa_swpac_handle_sleh_ctx`, `pipa_swpac_sign_user_ptr`, `pipa_swpac_patcher_init`, `pipa_swpac_patcher_is_enabled`, `pipa_swpac_try_patch`；
- `scripts/dagu/dagu.mk`：在 Adreno650 后 include 新 `package/drivers/SwPac/build.mk`，现在 20 个模块；
- `configs/dagu_macos_defconfig`：向 `CONFIG_XNU_EXTRA_LD_ARCHIVES` 末尾追加 `-Wl,-force_load,{tree}/build/dagu/libSwPac.a`；
- `package/core/Board/DaguBoardInit.cpp`：在 `dagu_board_init_run_bsd()`（xnu 的 vfsinit 之后早启 hook）里 weak-imported 调用 `pipa_swpac_patcher_init()` 然后 `pipa_swpac_probe()`（只在非 host-test 构建）。
- `scripts/dagu/rewrite-arm64e-pac.py` + `test-rewrite-arm64e-pac.py`：逐字复制自 pipa 的 scripts。

## 验证

- `python scripts/dagu/check-modules.py --device .` → PASS（20/20 modules，25 个脚本语法通过）。**没有编译 C++**（本机无 clang/make/Xcode）。
- `python -X utf8 scripts/dagu/test-rewrite-arm64e-pac.py` → 15 tests 中 14 个 ok；`test_cli_dry_run_stats_verify_and_json` 在 Windows 导致 `PermissionError` 写 temp 目录，非重写断言失败。需在 Mac/Linux 再跑一次确认 15/15。
- 未生成 libSwPac.a，`macho_gate` 的 EXPORTS/slot gate 未执行。

## 风险

1. `pipa_swpac_probe()` 里会 `OSTypeAlloc(PipaSwPac)` + `IOService::getPlatform()`；在 bsd_init 这个位置是否安全还没真机验证。pipa 是在 `LegacyDisplayProbe` 里调。若早期 IOKit 服务未可分配会失败；代码对 null 有保护，但还可能要挪到 L3 service 时机。
2. `DaguBoardInit` 的 host-tests 期望 19 个 hook 不变 — 我们没改 19-hook 表，只在 run_bsd 内直接调用 weak import，host-test 看不到。
3. `SwPacBoard.h` 是 pipa 文件名，代码里的名字仍 `pipa_swpac_*`；如果之后要改名，所有 xnu SW-PAC 弱导入名也要改，暂保持。
4. Tier 1 重写脚本还没接进 Kernel build 后处理流程：pipa 是在构建后手动 `rewrite-arm64e-pac.py`，本仓库还没有 `scripts/dagu` 构建的后处理钩子。
5. 本机没法编译确认 C++ 的 include/ABI；下一步应在 Mac/Linux 跑一次 `make -f scripts/dagu/dagu.mk SwPac` 和重写测试。

## 下一步

- 接 end-to-end 重写：build kernel 后运行 `scripts/dagu/rewrite-arm64e-pac.py <kernel.macho> --verify --stats`（以及 xHCI/FIPS 等 dagu 特定步骤如需）；
- 根据真机日志确认 SW-PAC init 的调用时机；
- 补存储/rebase 与 payload/runtime。