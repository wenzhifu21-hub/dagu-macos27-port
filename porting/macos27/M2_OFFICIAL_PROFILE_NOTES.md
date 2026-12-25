# M2：official UniXNU macOS 27.3 profile 事实（2026-12-25）

来源：[UniXNU/UniXNU](https://github.com/UniXNU/UniXNU) main 分支 API tree；以及 [macOS porting guide](https://github.com/UniXNU/UniXNU/blob/main/docs/porting/macos.md)。

- profile 名：`macos-27.3-26C5035r`（注意：没有 `-27` 短名；cli 里可能写作 `--os macos-27`，但 board 键必须用全名）。
- `arch = arm64e`，`xnu_version = 12377.121.6`，`xnu_revision = ac9718fb1af618d5ce8678d0dc6e8a58f252216f`，`target = macosx`，`ios_version = 27.0`。
- `profiles/os/macos-27.3-26C5035r/` 共 79 个文件：72 个 xnu patch + series + profile.toml + configs/macos.config。
- `configs/macos.config` 只有 3 行：`CONFIG_XNU_CRYPTO_BOOTSTRAP="prelinked"`、`CONFIG_XNU_NATIVE_CS_HASH_CACHE=y`、`CONFIG_XNU_UBSAN_MINIMAL_RUNTIME="DEBUG"`。
  -> macOS 27 的主要改动不在 config fragment，而在 **72 个 xnu-12377 patch**；不要以为把 pipa 的 56 个配置键抄过来就够了。
- 官方 porting guide 要求设备仓：新增 `<device>_macos_defconfig`；在 `[package.defconfig]` 里加 `"macos-27.3-26C5035r" = ...`；把差异放进 `[os_overrides."macos-27.3-26C5035r"]`。
- macOS 的 config_fragments 应包含 `arch:configs/common.config`、`soc:configs/sm8250.config`、`os:configs/macos.config`；patch_series 需要 `arch`、`soc:patches/xnu-12377/series`、`os:patches/xnu/series`、`device:patches/xnu/series`、`device:patches/xnu-12377/series` 等层。
- [UniXNU-sm8250-common @166235ec](https://github.com/FFT-infra/UniXNU-sm8250-common) 已经拉到 `refs/UniXNU-sm8250-common`；里面没有 macOS 配置、SW-PAC 或 xnu-12377 补丁，只有 2 个 SMP 补丁和一个 3 行的 sm8250.config。所以 macOS 工作不能依赖它自动完成。

## pipa 的 macOS 27.3 board override（要改造的对象）

pipa 在 `board.toml` 的 `[os_overrides."macos-27.3-26C5035r"]` 里做了大量覆盖：

- remove：`payload.skip_setup_tool`、`payload.skip_setup_args`、`payload.trust_cache_sha256`、`payload.adt.ipad_identity`、`adt.buttons`、`adt.product.u32.partially-occluded-display`；
- 单独一套 components.include（含 GopFramebuffer、ShengHidInput、QcomGeniSpi、AdrenoPM4 等）；
- kernel.defconfig = `pipa_macos_defconfig`；config_fragments = arch common + soc config + os/configs/macos.config；patch_series 有 5 段；
- payload.title、size_mib=224、timeout=1、panic_screen=False、整段 macOS kernel_args、text_fixups、install seed title/args、adt.identity/chip_id=6050、owned_memory_size=0x170000000、macos_identity=True 等；
- payload.runtime.target=macos27、build=26C5035r、gpu_addon=True、data_gib=60 等；
- adt.defaults.u32.sleep-disabled=1, vmm-present=1, kern.maxvnodes=49152；adt.product.u32.artwork-device-subtype=0, has-round-cornered-mac-display=0；bootimg.template=False.

dagu 现有的 board 是基于 iPadOS 17.7.11：components/defconfig/kernel_args/ADT 都与 pipa 不同（包括 8GB 机型的 memory map、屏幕 2560×1600、Himax touch、CS35L41 etc）。以上值只能当结构模板，不能直接复制数值（chip_id、owned_memory_size、UUID、kernel_args 均要按 dagu 调）。

## 下一步

1. 在本工作树新增 `porting/macos27/drafts/`：把 `os_overrides` 结构先做空模板（不接 board）。
2. 拉 official UniXNU 源码/依赖（这次 codeload 下载超时；源码树信息已通过 API 确认），随后用 `unixnu` 的配置解析验证 macOS profile 名和 field。
3. 从 pipa 的 macOS `kernel_args` 与 dagu 现有 `kernel_args` 做 union/diff，生成 dagu 版 draft；先不启动真机。