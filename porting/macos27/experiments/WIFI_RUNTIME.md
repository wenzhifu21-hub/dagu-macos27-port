# dagu macOS 27.3 Wi‑Fi 离线合并实验

本实验只检查 26C5035r 运行包能否容纳已禁用的 Wi‑Fi 客户端。合并包在临时目录中回读、验签，随后删除。程序仅向标准输出写入一行 JSON 报告。它不改写启动镜像、信任缓存或原运行包，不读私钥，不安装或启动服务，也不访问平板。

## Windows 或 macOS 宿主测试

从设备仓根目录执行，要求 Python 3.11 或更新版本。

```sh
python -B porting/macos27/experiments/test_wifi_runtime.py -v
```

测试使用合成 Mach-O 和模拟的签名工具，覆盖诊断包、Metal 包、路径冲突、异常压缩长度、权限和任务配置错误、签名摘要不符以及临时目录清理。真实验签仍需在 macOS 上执行。

## macOS 一次性检查

使用与设备仓并列的固定版本 `../UniXNU`、Xcode 和现有构建产物。运行目录中需要 `inputs.json`、`dagu-owner-trust.bundle` 及对应的 `dagu-helpers.bin` 或 `dagu-desktop.bin`。客户端需要本次构建的 `build/dagu-wifi/macos27/ROOT` 与 `wifi-only.bin`。

可在 `.github/workflows/macos27-build.yml` 中现有的 Wi‑Fi 客户端验收步骤成功后，在同一台运行器上以设备仓为工作目录执行以下命令。实验无需重新打包 boot.img。若只有单独的 Wi‑Fi 构建产物，需等待完整运行目录生成。

```bash
set -euo pipefail
runtime=out/dagu/macos-27.3-26C5035r/dagu_macos/runtime
opts=()
if [[ -n "${DAGU_METAL_TREE:-}" ]]; then opts+=(--metal); fi
python -B porting/macos27/experiments/wifi_runtime.py --runtime-dir "$runtime" "${opts[@]}"
```

手工检查诊断包时省略 `--metal`，检查 Metal 包时显式加上它。脚本拒绝所选类型与清单不符的基包。退出码 0 表示验收通过。诊断包合并后应有 5 个文件、3 个已验签的 Mach-O，Metal 包应有 11 个文件、5 个已验签的 Mach-O。报告还给出三个包的 SHA-256、合并字节数、`disabled=true` 和 `installed=false`。

## 验收范围

1. 核对原运行包和公开信任缓存与 `inputs.json` 的路径及 SHA-256。使用原有 `macos27_runtime.check_addon` 检查基包。先限制压缩包长度和解压预算，再解析条目。
2. 调用 `build-addon.py` 的 `pack()` 检查本机暂存树、签名和 sheng 后端符号，要求重新生成的字节与 `wifi-only.bin` 完全相同。客户端仅允许 0755 的 arm64e 程序、0644 的配置与 0644 的任务 plist。配置必须仅含 `ap_scan=1` 和一个换行符。plist 必须与构建器生成的禁用模板完全一致，不接受额外字段或网络凭据。
3. 保留基包和客户端所有原始压缩条目，只更新 NGPUADD2 头。回读时逐项比较路径、顺序、权限和解压内容。任何冲突或替换都会失败。
4. 使用 UniXNU 的 `addon_hashes` 逐个严格验签，另验 Metal bundle 和客户端的 4096 字节代码页、标识、临时签名与内嵌 CDHash。结果必须精确等于原 owner 摘要集合加上一个新的客户端摘要。原信任缓存没有这个新增摘要，合并包不能直接用于启动。

本实验没有改变正式构建的文件白名单、内核启动参数和 launchd 设置。通过验收仅说明离线合并符合约定。控制通道、固件上电、关联、DHCP、DNS 与系统 Wi‑Fi 菜单均未在真机验证。
