# 小米平板 5 Pro 12.4 的 macOS 27.3 移植

目标机为 `dagu`、`22081281AC`、12 GB + 512 GB，目标系统为 `26C5035r`。代码维护在 [codex/dagu-26c5035r](https://github.com/wenzhifu21-hub/dagu-macos27-port/tree/codex/dagu-26c5035r)。本目录中的早期审计和单 APFS 方案仅供追溯。

**实机启动核不满足原生 arm64e 的必要条件，请勿刷写或反复启动。** [独立 EFI 检查](experiments/efi_probe/README.md) 能显示诊断页并正常返回菜单，未启动 XNU。启动核未报告地址认证或通用认证。其他核缺少逐核实测。对照[上游要求](https://github.com/UniXNU/UniXNU/blob/ccd2dc1b4e25d518e007812f39ce375164c8cebe/docs/porting/arm64e.md#L24-L33)和[隔离模拟器诊断](experiments/cpu_diagnostic/README.md)，目前不能把任何构建标为真机候选。下表中既有构建的成功记录只适用于各自提交。

[早期引导记录](experiments/TRACE_BOOT.md)、[Windows 只读供盘](WINDOWS_USB.md)与[双系统验收](NEXT_STEPS.md)仅供工程追溯。目标机保留 Android，没有准备安装分区。

## 各阶段的证据

| 对象 | 已做的验证 | 尚不能据此认定的功能 |
|---|---|---|
| [Intel Mac 完整构建](https://github.com/wenzhifu21-hub/dagu-macos27-port/actions/runs/52112436143/job/161140387834) | 34 套板级测试，Stage B、A650 运行包、RAM 固件、签名三卷与内核配对，Windows 本地 37 项验收及 4,263,936 块验证通过 | 首次临时启动未见 UEFI 或系统盘请求，未证实运行到 XNU |
| XNU 12377.121.6 | 干净源码依序应用 185 个补丁，工作树和临时索引的六阶段结果一致。完整配置有 20 个板级模块，18 个 force-load 项 | 原生 CPU 能力、调度、功耗和应用兼容性 |
| [macOS 宿主测试](https://github.com/wenzhifu21-hub/dagu-macos27-port/actions/runs/52083989940) | 34 套通过，包含 Wi-Fi 292 项 | 无线射频、音视频、传感器及其他硬件的实际运行情况 |
| [三卷检查](https://github.com/wenzhifu21-hub/dagu-macos27-port/actions/runs/52079503913) | OS、SystemOS、App 三个原盘的大小、SHA-256、APFS 结构和卷 UUID 匹配 | 系统已挂载、launchd 已启动 |
| [UEFI 与压缩传输测试](https://github.com/wenzhifu21-hub/dagu-macos27-port/actions/runs/52082528197) | 真实 dagu 固件、24 节点 ADT，测试 FAT 的 224 个压缩块逐块解码后整盘摘要相同 | 原厂加载器能识别带真实系统的引导镜像 |
| [签名与 Data](https://github.com/wenzhifu21-hub/dagu-macos27-port/actions/runs/52082235769) | 三卷合计 4,263,936 块认证通过，SHNGROOT 文件 17,603,493,888 字节，16 GiB Data 种子 21,672,080 字节，UUID 独立 | 分区准备、真机 APFS 挂载和数据持久化 |
| [完整 Stage B](https://github.com/wenzhifu21-hub/dagu-macos27-port/actions/runs/52088499640) | 带显示、触摸、传感器和 arm64e ath11k 的预链接及导入检查成功。该次工作流后续固件步骤未完成 | 开机、桌面和外设 |
| [A650 独立构建](https://github.com/wenzhifu21-hub/dagu-macos27-port/actions/runs/52092377141) | Mesa、Rust、着色器验证、插件签名和运行包检查通过 | AGX 匹配、GPU 命令完成及真实渲染 |
| [内存启动固件](https://github.com/wenzhifu21-hub/dagu-macos27-port/actions/runs/52100304779/job/161099427568) | Linux 生成的 RELEASE 固件和启动头内的 FD 相同。104 个文件中保留 6 个必要组件并排除 9 个磁盘或日志组件。224 块合成 FAT 回读成功 | 真机 ABL 和 12 GB 版内存分布 |
| [早期 Stage A](https://github.com/wenzhifu21-hub/dagu-macos27-port/actions/runs/52078460391) | 得到供测量的内核。Legacy 为 483 槽和 0x23a0 字节，HID 为 334 槽和 0xd0 字节 | 此阶段未链接完整显示、触摸和传感器，不能用于启动 |

## 代码入口和默认行为

- [机型配置](../../board.toml) 与 [defconfig](../../configs/dagu_macos_defconfig) 使用上游 arm64e。顺序为 98 个架构补丁、2 个 SoC 补丁、77 个系统补丁、1 个板级补丁、[5 个兼容性修复](../../patches/xnu-12377/native-series)和 2 个存储补丁。旧认证兼容模块已退出构建。单独的 [MacProviders](../../package/core/MacProviders/build.mk) 只在 Stage A 补齐七个显示、触控和传感器符号，Stage B 必须由对应驱动提供。两阶段都验证原生认证和 VerifiedRoot 链接标记。
- 固件使用 6 GiB 内核窗口，ADT 声明 7 GiB 连续内存。EFI 快照覆盖第六版窗口，未取得 XNU 交接时最终内存图。8 核按 4E + 4P 描述，默认单核。计时器物理频率为 19.2 MHz，面向系统的时间基准为 24 MHz。
- [显示适配](../../scripts/dagu/dagu-gop-display.py) 先按目标系统的实际类表校验，再生成实现。首测走 GOP 和 CPU 拷贝，固定 60 Hz。诊断版不带 Metal，桌面实验版额外带 A650 Metal 插件。两者都未启用 DPU 直接扫描或 120 Hz。1600×2560 模式按 12.4 英寸估算为 243 PPI。Adreno 库入链不表示 GPU 加速可用。
- [触摸](../../package/drivers/Touch/MACOS27.md) 默认使用绝对指针，支持可选双指滚轮和抬起重试。`dagu-touch-direct=1` 请求独立十指屏幕，按内建显示标识匹配事件服务。触控、手势、触控笔与坐标映射仍需实机验证。同时按住两个音量键再松开会发送 Option-Command-F5，尝试打开可选择屏幕键盘的辅助功能面板。可用 `dagu-a11y-keys=0` 关闭。USB 设备模式可选[只读控制台](../../package/drivers/Usb/README.md)或独占的 Windows 供盘。[主机模式的硬件与 ABI 差异](USB_HOST.md) 另有记录。
- [签名根盘](../../scripts/dagu/macos27_root.py) 对三个卷分别建立签名策略。内核校验独立公钥、固定的卷摘要和 UUID，读数据时逐 4 KiB 验证。使用 PC 供盘时这些卷由电脑提供。使用内置存储时需要将来的独立 `unixnu` 分区。早期的 GPT 文件测试工具只用于检查输入，不能替代此格式。
- [Data](../../scripts/dagu/ramblock_cow.py) 保持 16 GiB 逻辑容量和原始种子身份。内存写时复制预算为 512 MiB，含索引，另有[单次请求暂存开销](../../package/drivers/UfsDisk/MACOS_DATA.md)。预算耗尽时返回错误。退出或重启丢失变更。内存压缩走 `vm_compressor=2`，保留种子里指向系统模板的 `/Library/Apple` 链接，可能限制软件包安装。未开启持久化和日志窗口。
- [启动辅助程序](../../scripts/dagu/macos27_runtime.py) 诊断模式仅打包 `apfs_boot_util` 和 `unixnu-absentd`，用 Xcode 分别签名并检验。校验三份原始信任模块原样保留。关闭 iPadOS SysHook 注入，不预置用户、默认密码或自动登录。
- [Wi-Fi](../../package/drivers/Wifi/macos27/README.md) 区分内核库、固件、客户端和用户服务。独立客户端包默认禁用，不进入首启包。不包含真实用户凭据。尚未完成联网、蓝牙、音频、相机、休眠和充电温控实测。
- USB 临时启动先于 UFS 初始化返回。音频 ADSP 和传感器 SLPI 的现有固件读取器依赖本地 modem 分区，因而这两条路径当前不可用。[DSP 输入预检](experiments/DSP_INPUTS.md) 只核对已解包文件的结构和长度。[Wi-Fi 临时合并实验](experiments/WIFI_RUNTIME.md) 保留客户端禁用状态。两项实验均独立于首启包。
- 电池和充电状态采用观测模式，充电电流写接口在此配置中关闭。RTC 和 TSENS0 CPU 温度采样已接入。测温只提供监测，不构成经过验证的热保护。休眠唤醒、动态调频与持续负载仍待实机验证。

## Windows 复验

[本地还原步骤](WINDOWS_USB.md)包含三卷获取、单日密文附件校验、成对重建和串口协议。

在本设备仓根目录执行。相邻目录应有固定版本的 `../UniXNU` 和完整子模块。需要 Python 3.11 以上、cryptography、Git、OpenSSL 3、Zig 0.15.2、MSVC x64 编译工具和 Windows SDK。将 Zig 所在目录加入 PATH 或用 `--zig` 指定可执行文件。

```powershell
python porting/macos27/verify_windows.py
```

可用 `--xnu <本地 XNU 克隆>` 复验 [185 项补丁链](check_patch_chain.py)，要求本地 Git 对象库含 `ac9718fb1af618d5ce8678d0dc6e8a58f252216f`。脚本使用隔离的临时索引，核对源码、补丁顺序摘要和最终 Git 树 `cd7abacc5f18dd544f664c3802388a1974233190`。可用 `--mu <Mu_Basecore>` 另行复验 EFI。旧内核可作 `--candidate` 的 ABI 对照，无法通过当前的 `--final` 原生链接检查。

带 `--candidate <kernel.macho>` 会额外实测显示、HID 和 USB ABI，同时需要同级 `../uefi-dagu` 下的 dagu 和 pipa 设备树。仅对成对构建的只读诊断内核再传 `--final`，要求具体驱动、网络库、Data 内存写入标记、三组存储标识和 UFS 只读标记。Windows 上缺少 GNU Make 时会跳过 Make 选择测试，Xcode 签名测试仅在 macOS 执行。无任何设备操作。

[内存选择测试](experiments/test_dagu_window.py) 用 DarwinBoot 的实际 C 函数和模拟 EFI 内存表核对 6 GiB 窗口、96 MiB 额外保留量和 64 个排除区间。实用入口为 `python porting/macos27/experiments/test_dagu_window.py`。当存在低地址空洞或固件分配失败时，若高区仍有可用内存，选择器可能越过 ADT 声明的末端。下限本身不限制末端。以设备的实际 EFI 表和最终选择为准。

已生成的签名根盘可以在 Windows 重新验证。使用独立记录的内核公钥锚摘要，不能仅信任随镜像提供的摘要。新构建的根盘目录含公钥，不需要私钥。

```powershell
python porting/macos27/verify_root.py <根盘文件> --public <owner-public.pem> --anchor-sha256 <内核记录的锚摘要>
```

## 完整构建

以 [内核工作流](../../.github/workflows/macos27-build.yml) 为可执行步骤，另有 [独立宿主验证](../../.github/workflows/dagu-validation.yml)、[系统卷验证](../../.github/workflows/dagu-media.yml) 及 [固件验证](../../.github/workflows/dagu-firmware.yml)。工作流使用相邻的 `device`、`UniXNU` 和 `uefi-dagu` 目录。所有 UniXNU 命令选择 `--os macos-27` 和 `dagu_macos_defconfig`。切勿直接套用根目录 iPadOS 构建或安装说明。不要额外传入 `--trust-cache`、`--owner-trust-cache` 或 `--gpu-addon`，这可能跳过启动助手构建或与当前 profile 冲突。

1. 在干净目录中获取固定工具链、XNU、目标 IPSW 组件和依赖项。先临时去掉显示、触摸和传感器构建候选内核，审计目标类 ABI。
2. 验证并重建 ath11k，恢复完整板级配置，再预链接并检查所有驱动、原生镜像的 chained imports、最终 fileset 和各归档。使用 `DAGU_UFS_READ_ONLY=1`。对其他构建模式需使用单独的干净目录。
3. 构建 UEFI。调用 `fetch-macos27-volumes.py --images <新目录>` 提取原盘。使用 `macos27_root.py --prepare --images <原盘目录> --workspace <新密钥目录> --output <新根盘目录>` 创建并验证全套策略。留存原始密钥目录，后续可用 `--assemble` 在 Windows 复验和重组，要求已有原盘与已签名策略。
4. 将 `DAGU_ROOT_PUBLIC_PEM` 指向本次策略的 `build/verified-root-host/keys/owner-public.pem`。仅首次创建安装种子时使用 `build kernel payload --init-data`。随后沿用同一份 Data 和同一平台标识，核实 UUID 已编入内核。构建菜单、ADT、FAT 和 Android v1 容器，用 `check_handoff.py --boot <boot.img> --root-dir <根盘目录>` 对照同一构建树逐层回读。
5. CI 使用一次性身份和密钥，完成后销毁。默认仅保留文本诊断。受限定的 `[sealed boot]` 可另存 1 天启动镜像密文，密钥和系统卷不会作为附件发布。任何下载的固件、系统卷、备份、密钥和镜像都不应提交。仅 Windows 环境无法直接复现需要 Xcode、APFS 和 macOS 系统工具的步骤。

桌面构建默认选择 Apple Silicon 宿主。推送时同时指定 `[desktop]` 和 `[intel metal]` 可选 Intel Mac，使用 LLVM 20 和独立的着色器工具环境，仍然生成 arm64e 目标。[Intel 独立验证](https://github.com/wenzhifu21-hub/dagu-macos27-port/actions/runs/52108194393) 已通过 A650 插件编译、验签和运行包检查。使用 USB 内存启动路径还需 `[usb root]`。

## 桌面图形验证

在 26C5035r 中，Legacy 的 470 槽为只读的 `are_timings_enabled() const`，471 槽为 `clear_up_swap_queue_gated()`。两者必须分别覆写。早期移植把查询当作取消，会在查询时清掉有效帧。新检查同时确认原始 471 槽、编译生成的两个签名及成品中的两个实现。旧版即使曾通过整盘校验也不作为首启候选。

[CPU 读取前等待 A650 的实验](experiments/test_cpu_fence.py) 只在临时副本中运行，可用 `python porting/macos27/experiments/test_cpu_fence.py --zig <zig.exe>` 测试。它在单环上等待第一次观测到的提交序号，250 ms 后停止轮询并保留上一帧，等待系统清理队列。前提是 GPU 提交先于交换帧。尚无实机证据，未将这个实验编入默认镜像。

[sheng 的 macOS 实测](https://github.com/UniXNU/UniXNU/blob/ccd2dc1b4e25d518e007812f39ce375164c8cebe/docs/devices/sheng.md) 记录过没有可用 Metal 设备时 WindowServer 反复退出的现象。对本机，亮屏、内核控制台、WindowServer 首帧、Dock 与 Finder 可操作需要分别验收。

固定版本的 NativeMetal 只接受 A740 和 A750。dagu 保留 A650 的 20 个已知接口，不宣告未经本机证明的缓存一致性。单独的 [A650 工作流](../../.github/workflows/dagu-metal.yml) 选择 Mesa Turnip、metal2vulkan 和 AdrenoMetal，在新目录中应用 A6xx 缓冲区及共享内存协商补丁。共享内存仍要求 HOST_VISIBLE 和 HOST_COHERENT。即便编译通过，也需验证驱动内存属性、设备发现和实际队列提交。

实验版仅在同一受控构建机通过独立图形构建后才可组合。在 `build kernel payload` 时把 `DAGU_METAL_TREE` 设为 `scripts/dagu/macos27_metal.py --tree` 所创建的目录，追加 `--kernel-arg dagu-gpu-start=1 --kernel-arg dagu-metal=1 --kernel-arg gpu-addon=1`，并用 `test_macos_hooks.py --runtime-dir <目录> --metal` 核验。仅加入签名的 Metal bundle 和发布标记，不加载独立客户端、自动任务或 iPadOS 插件。保留无此环境变量且无三个开关的诊断构建，以便分别定位早期启动与图形问题。

## GitHub 来源

- [UniXNU 主框架 ccd2dc1](https://github.com/UniXNU/UniXNU/tree/ccd2dc1b4e25d518e007812f39ce375164c8cebe) 提供 OS profile、调度构建、VerifiedRoot、DarwinBoot 及驱动。板级修改只在本设备仓生效。
- [hysonli1/UniXNU-dagu](https://github.com/hysonli1/UniXNU-dagu) 和 [dagu UEFI dbfb86c](https://github.com/hysonli1/UniXNU-uefi-dagu/tree/dbfb86c09ec253a61535ea4096abe8b4f164b510) 提供本机板级底座。
- [Moechan-X 的同机型记录](https://github.com/UniXNU/UniXNU/blob/ccd2dc1b4e25d518e007812f39ce375164c8cebe/docs/devices/dagu-moechan-x.md#L112-L138)、[Winmannp 的 iPadOS 启动记录](https://github.com/Winmannp/dagu-unixnu-ipados-preview) 和 [mx755816191 的移植记录](https://github.com/mx755816191/dagu-unixnu-guide) 用于核对临时引导、菜单与 USB 枚举。不同内存与固件版本的记录无法代替 12+512 GB 目标机实测。
- [DevEslam1/UniXNU-pipa-macos27](https://github.com/DevEslam1/UniXNU-pipa-macos27/tree/a45eb59b566925bd4a76c9619e3f85cfb310290c) 提供 SM8250 的缓存维护、显示和输入参考。其公开说明列出的认证限制不符合主线原生要求。两机面板、设备树和电源配置需分别核对。
- [UniXNU-sheng](https://github.com/UniXNU/UniXNU-sheng) 用于核对 26C5035r 的类表和签名存储设计。[Ath12kWifi](https://github.com/UniXNU/Ath12kWifi/tree/61c3fac122ccfdc54c4adc70eae93c545918928c) 用于核对网络接口。[RamBlock](https://github.com/UniXNU/RamBlock/tree/847e7207056bd9d2b93543b43cc272fdf6ebf57d) 使用固定源码，在构建目录中生成本机变体。
