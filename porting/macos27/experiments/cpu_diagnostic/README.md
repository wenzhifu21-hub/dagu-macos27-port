# dagu macOS 27.3 的 XNU 入口复现实验

这套脚本在本地 QEMU 中检查第六版 USB-RAM 镜像的早期 CPU 路径。
**默认模式退出码 0 表示复现了第六版已知故障。平台对照模式的 0 只表示复现了两条不同的驱动路径。** 两者都不能证明平板已启动 XNU 或 macOS。
报告中的 `hardware_tested` 和 `macos_boot_confirmed` 始终为 `false`。

## 运行条件

- 在 Windows 的设备仓根目录运行。使用 Python 3.11 以上版本，本次为 3.14.4。
  合成测试不需要固件、QEMU、Zig、Capstone 或真机。
- 完整实验用 QEMU 11.2.0 的 `qemu-system-aarch64`、Zig 0.15.2 和 Capstone 5.0.6。
  在当前 Python 环境中提供 `capstone` 模块。只用可信的本地工具和镜像。
- 保留与设备仓同级的 `UniXNU` 框架目录。入口来自
  [UniXNU/UniXNU 的 qemu-entry](https://github.com/UniXNU/UniXNU/tree/ccd2dc1b4e25d518e007812f39ce375164c8cebe/scripts/qemu-entry)，
  许可为 `BSD-2-Clause-Patent`。脚本按 LF 规范化换行后核对 `entry.S` 和 `link.ld` 的固定 SHA-256。
  只在临时副本中将链接基址从 `0x40080000` 改为 `0x40200000`，按镜像布局传入
  `BOOT_ARGS_PA` 与 `KERNEL_ENTRY_PA` 编译。源仓、内核、CPU 指令集、签名和异常处理代码保持原样。
- `DAGU_SCRATCH` 指向仓库之外、已有且仅本人可访问的本地目录。请预留充足的内存和磁盘空间。
  每次运行会创建临时子目录并在正常退出时清理。意外中断后检查是否残留私有文件。
  镜像、回读文件、报告和原始日志均留在本机，不提交或上传。

## 运行方法

先做合成测试。它们检查装载范围、错误入口、文件来源、异常顺序、回返地址、日志上限和超时处理。

```powershell
$cpu = '.\porting\macos27\experiments\cpu_diagnostic'
python -B -W error "$cpu\test_diagnose.py" -v
```

将 `DAGU_QEMU`、`DAGU_ZIG` 设为相应可执行文件的本地完整路径。
`DAGU_BOOT` 是先前通过验收的本地 USB-RAM 启动镜像。
`DAGU_BOOT_SHA256` 应取自独立可信的验收记录。从待测文件现算的值无法证明来源。
以下命令只改变虚拟机 RAM 容量，分别保留两个 JSON 报告。

```powershell
$common = @(
    '--qemu', $env:DAGU_QEMU,
    '--zig', $env:DAGU_ZIG,
    '--scratch', $env:DAGU_SCRATCH
)
$source = @('--boot', $env:DAGU_BOOT, '--sha256', $env:DAGU_BOOT_SHA256)
foreach ($ram in 8320, 9216) {
    $report = Join-Path $env:DAGU_SCRATCH "cpu-$ram.json"
    python -B "$cpu\diagnose.py" @common @source --ram-mib $ram > $report
    if ($LASTEXITCODE -ne 0) { throw "CPU diagnostic returned $LASTEXITCODE" }
}
```

已有可信 FAT 回读目录时，可用下行替换上面的 `$source`。这里的摘要专指 `receipt.json`。

```powershell
$source = @('--fat-dir', $env:DAGU_FAT_DIR, '--sha256', $env:DAGU_RECEIPT_SHA256)
```

该目录应含 `windows_boot.check_fat` 生成的回读字典所保存的 `receipt.json`，以及同次回读的
`kernel.macho`、`kernel.macho.adt`、`kernel.macho.trustcache`、`kernel.macho.gpuaddon` 和
`scratch-data.img`。脚本逐一复核文件摘要。完整镜像路径会先核验整包摘要，解析 Android v1
启动头和 FAT。两个入口都验证 ADT、启动参数、GPU 附加包的签名代码页与所有者 CDHash、Data 卷和内核 UUID
绑定、内外层 `LC_UNIXTHREAD` 和段边界。这里不重新验收系统卷。

QEMU 使用 `virt,gic-version=3,virtualization=off,secure=off`、单核单线程 TCG、EL1 和 19.2 MHz
计数器。只装入两个本地临时文件。网卡及监视器停用，不连接真机、实盘或外部串口。
默认每个 CPU 35 秒，`--timeout` 允许 1 至 60 秒。每次最多读取 512 KiB 输出，收齐 8 次未定义指令或断点异常、
到达 `_panic` 或触及上限便停止。标准输出仅保留筛选后的 JSON，进度走标准错误。

| 退出码 | 含义 |
| --- | --- |
| 0 | 三个模型均复现第六版参考故障，`reproduced=true` |
| 1 | 输入、工具、装载或跟踪记录校验失败 |
| 2 | 命令行参数错误 |
| 3 | 观察结果不同，或达到时间、字节上限而未复现 |

## 已实测的模拟器结果

2026-12-29 UTC，本地运行上述两种容量。9216 MiB 的整包与 FAT 入口报告相同。
8320 与 9216 MiB 的 FAT 报告只有 `memory` 字段不同。两组均核对 24 个 ADT 节点、
744 字节命令行和 4 个所有者 CDHash。三种模型都观察到 `__start`、`_start_first_cpu`、`_arm_init`
的实际 PC 和预期 X0。前两处传递物理地址，后一处传递虚拟地址。

| QEMU CPU | 两组 RAM 下的共同观察 |
| --- | --- |
| `cortex-a55` | `_arm_init+0x5d4` 的 `pacda` 首次未定义，随后 `fleh_dispatch64+0x0` 的 `pacia` 连续 7 次未定义，ESR 为 `0x02000000` |
| `cortex-a76` | 与 A55 的异常顺序、指令、地址和 ESR 相同 |
| `max` | 经过 `_arm_vm_init`、`_arm_vm_prot_init`、`_kernel_bootstrap_thread`。84 次数据异常均返回原 PC，随后 `_vm_sanitize_addr_size+0x1e4` 的 `brk` 产生 ESR `0xf200bffc`，进入 `_panic` |

以上三个位置的 ELR 依次为 `0xfffffff00c65a114`、`0xfffffff00bcb961c`、`0xfffffff00bc357c0`。
匹配条件严格绑定此次参考轨迹，包括 84 次数据异常和相应返回。新构建若返回 3，应先检查差异。
开发时曾在比较里多跳过一个 `_arm_init`，导致 `max` 误报。已改为仅略过前两个物理入口，
并添加了成功轨迹、过早异常和少一次回返的测试。

## 已核对的内存范围

地址区间左闭右开。QEMU 的 RAM 起点来自 `virt` 机器。

| 区域 | 物理范围 | 用途 |
| --- | --- | --- |
| QEMU 8320 MiB | `[0x40000000, 0x248000000)` | 覆盖 XNU 窗口，距 ADT 末端差 896 MiB |
| QEMU 9216 MiB | `[0x40000000, 0x280000000)` | 覆盖整个 ADT 声明区间 |
| ADT 声明 7 GiB | `[0xc0000000, 0x280000000)` | 设备树给出的范围 |
| XNU 窗口 6 GiB | `[0xc1004000, 0x241004000)` | 模拟器假定排除区数量为零 |
| 早期装载与分配余量 | `[0xc1004000, 0xd22c8000)` | 总长 `0x112c4000`，含 96 MiB 余量 |

物理基址 `0xc1004000` 和虚拟基址 `0xfffffff007004000` 对 32 MiB 的余数均为 `0x1004000`，
两者均未对齐到 32 MiB 边界。按 2 MiB 整块创建的临时映射两端相对 XNU 窗口均低 16 KiB，
覆盖了本次所有早期装载对象。入口为 `0xc5cbd490`，参数为 `0xca4ec000`，ADT 为 `0xca4f0000`，
`topOfKernelData` 为 `0xcc2c8000`。装载器为早期分配保留
`max(32 MiB, window / 64) = 96 MiB` 连续内存，属于该窗口内的临时余量，不涉及磁盘分区。

对应代码在框架的 `drivers/DarwinBoot/DarwinBootPkg/Driver/` 中。
`DarwinBoot.c` 第 678–684、1241–1243 行设置布局及 `TopOfKernelData`，
第 731 行执行 `MemorySizeActual = WindowSize - Excluded`，第 1424、1447 行写入装载信息并处理 EFI 内存图。
`MemoryWindow.h` 第 22 行定义 `DARWIN_WINDOW_RESERVE`。对应 XNU 的
`osfmk/arm64/arm_vm_init.c` 第 357–369、541–608、2333–2334 行读取排除区并核对余量。

## 平台对照

使用同一套已核对的 `$common` 和 `$source`，另选固定 9,216 MiB 的 Cortex-A710。诊断使用一个虚拟 CPU 和 19.2 MHz 计数器，以指令计数推进虚拟时间。只保留预先列出的函数入口，不输出原始寄存器、屏幕内容或输入数据。每组限时与输出上限独立执行。

```powershell
python -B "$cpu\diagnose.py" @common @source --ram-mib 9216 --platform-compare
```

运行时先用 [check_handoff.py](../../check_handoff.py) 校验真实 dagu 设备树，再在仓库外的临时目录建立三份来宾内存。原始文件只读。第二份只修改 GIC 子节点的地址及长度。第三份同时把 PSCI 改为 HVC，并只保留启动核。设备树缩短后的空位清零，启动参数里只更新树长，信任缓存、Data 和图形包的装载位置保持一致。虚拟配置不能通过真机平台检查。

| 模型输入 | 第六版的观测 |
| --- | --- |
| 原始平台 | `ArmCpu::mapGic` 后进入 `AppleARMCPU::start`，随后 panic |
| 仅更换 GIC | 进入 GIC 分发器和重分发器初始化、BSD 初始化，随后在启动其他核心时发生异常 |
| 单核、虚拟 GIC 和 HVC | 进入板级 BSD 初始化，旧版电源探测时发生异常 |

`platform_difference_observed` 要求观察到上述不同的 CPU 驱动路径。第三组在到达电源探测之后可以继续运行。返回 3 表示路径不符或证据不足。A710 支持指针认证，不能代表骁龙 870。这里的单核配置仍保留启动核原有的设备类型字符串，其他高通外设没有虚拟模型，未挂接任何真实 USB 或磁盘。

物理地址来自[小米 Kona 设备树](https://github.com/MiCode/kernel_devicetree/blob/67080b597df1100b7813bcfc9cf80aa9bc05766d/qcom/kona.dtsi#L649-L656)。虚拟控制器与 PSCI 方法参考 [UniXNU 的 QEMU 设备树](https://github.com/UniXNU/UniXNU/blob/ccd2dc1b4e25d518e007812f39ce375164c8cebe/scripts/qemu-entry/make-dt.py#L114-L128)。地址换算依据 [ArmCpu::mapGic](https://github.com/UniXNU/UniXNU/blob/ccd2dc1b4e25d518e007812f39ce375164c8cebe/drivers/ArmCpu/ArmCpu.cpp#L516-L580)，保留 dagu 的总线基址。

## 真机仍待验证

本实验直接进入 CPU 探针，未运行小米固件和完整 UEFI。
ADT 副本的 `darwinboot-loader-inputs` 留零，未取得真机的最终 EFI 内存图。
补齐虚拟机 RAM 后，三个 CPU 模型的这些异常都未改变。这个结论仅适用于本实验。
它不能确定真机首个异常、12 GB DDR 可用范围、硬件安全性、USB 供盘、图形加速或交互性能。
`max` 是 QEMU 能力模型，不能代表平板处理器。判定真机原因仍需独立的现场证据。
本脚本不执行或授权任何设备操作。

可对照 [pipa 的移植记录](https://github.com/DevEslam1/UniXNU-pipa-macos27/blob/main/docs/LESSONS-LEARNED.md)
与 [dagu 的板级配置](https://github.com/hysonli1/UniXNU-dagu/blob/main/board.toml)。
上游案例用于选择检查点。这里的地址和结论均限于本次 dagu 镜像。
