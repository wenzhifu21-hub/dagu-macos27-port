# dagu 07 启动核与内存诊断

这是一款独立的 AArch64 UEFI 应用。它只读取启动核的 CurrentEL、MIDR、ISAR1、ISAR2、MMFR0、CNTFRQ 和一份 EFI 内存图。它不请求写盘、改 EFI 变量、复位设备、启动其他核或执行 XNU。启动它的固件和菜单另有自己的驱动与控制器初始化流程。

完整页显示约 45 秒后自动返回菜单。`returned Success` 说明诊断程序完成。CPU 不满足要求时，诊断程序仍可正常返回。该画面不代表操作系统启动。

## 解读页面

从完整标题抄到最后一行，按 ASCII 保存。保留空格，尤其是低地址段起点前的两个空格。CRC32 覆盖末行之前的每一行及行尾 LF，能检出常见转录错误，不能认证照片的来源。

```powershell
$p = 'porting/macos27/experiments/efi_probe'
python -B "$p/read_report.py" ./screen.txt --assess
python -B "$p/test_read_report.py"
python -B "$p/test_pack.py"
```

缺地址认证、通用认证或 4 KiB 页会明确报告 `unsupported`。三个条件都满足时仍为 `unverified`。需要按[主线 arm64e 要求](https://github.com/UniXNU/UniXNU/blob/ccd2dc1b4e25d518e007812f39ce375164c8cebe/docs/porting/arm64e.md#L24-L33) 在所有启用的核上另行核实密钥寄存器、EL0 和 EL1 指令行为。单页不会判为具备真机启动条件。

内存范围为左闭右开。按 4 GiB 界线拆分可用类型，单独统计未描述的空洞和已描述的保留范围。第六版窗口从 `0xc1004000` 起，宽 6 GiB，头部需连续的 `0x112c4000` 字节。最多 64 段排除范围，超过时使用加载器原有的合并算法。头部只计空闲内存，窗口另计加载器内存。应用快照无法替代退出固件时的最终内存图。新内核尺寸变化需重新计算头部。

## 编译和宿主验证

从设备仓根目录运行。使用完整的同级 [UniXNU](https://github.com/UniXNU/UniXNU/tree/ccd2dc1b4e25d518e007812f39ce375164c8cebe) 及其子模块和 [Mu_Basecore](https://github.com/microsoft/mu_basecore/tree/cfb93724a06ff86ff5ba971413368a7809ee42a5) 的 MdePkg 头文件。Windows x64 需要 MSVC、Windows SDK，在 `ZIG` 指向 Zig 0.15.2 的环境中执行。Linux 需要 clang 和 lld-link。若使用精简 Mu 目录，可通过 `--gop` 单独提供同一提交的 GraphicsOutput.h。构建器会检查该头文件、原版字体和 DarwinBoot 内存算法的摘要。

```powershell
python -B "$p/test_probe.py" --mu "$env:DAGU_MU"
python -B "$p/build.py" --mu "$env:DAGU_MU" --output ./PROBE.EFI
```

测试直接编译生产代码。主机测试仅替换六次寄存器读取，用模拟固件检查无序内存图、非法描述符、地址边界、终端、GOP 和定时器。两次独立构建的 EFI 字节须相同，PE 审核检查系统指令、导入表和可执行段约束。单靠这些检查无法保证第三方 EFI 的安全。

[pack.py](pack.py) 仅支持固定的内存固件，使用独立提供的 EFI 摘要复核菜单和 64 MiB FAT，逐字节重建并回读容器。提供本地 `DAGU_PROBE_FIRMWARE` 可启用额外测试。仅用于已有本机材料，不随代码分发固件或镜像。[VM 复验](VM.md) 在两种隔离环境中检查菜单、图形和返回时间。[内核诊断](../cpu_diagnostic/README.md) 是另一套实验。这里的工具均无设备操作步骤。
