# dagu 的 UEFI 内存发现诊断补丁

只对 [hysonli1/UniXNU-uefi-dagu 的 dbfb86c](https://github.com/hysonli1/UniXNU-uefi-dagu/tree/dbfb86c09ec253a61535ea4096abe8b4f164b510) 生效。[stage_plan](./__init__.py) 在临时目录应用 [补丁](./dagu-ram.patch)，检查三个文件的输入和输出 SHA-256，返回供 `ram_firmware.staged` 使用的原始和修改字节。调用 `stage_plan(root)` 本身不改工作树。它保留每个文件原有的 LF 或 CRLF 换行符。

## 已读取的调用路径

- [dagu.fdf 第 87 行](https://github.com/hysonli1/UniXNU-uefi-dagu/blob/dbfb86c09ec253a61535ea4096abe8b4f164b510/Platforms/Xiaomi/daguPkg/dagu.fdf#L87) 含 `RamManagerDxe.inf`。[QcomPkg 第 30 行](https://github.com/hysonli1/UniXNU-uefi-dagu/blob/dbfb86c09ec253a61535ea4096abe8b4f164b510/Silicon/Qualcomm/QcomPkg/QcomPkg.dsc.inc#L30) 选择高通的 `RamManagerLib`。
- [驱动第 194–226 行](https://github.com/hysonli1/UniXNU-uefi-dagu/blob/dbfb86c09ec253a61535ea4096abe8b4f164b510/Silicon/Silicium/SiliciumPkg/Drivers/RamManagerDxe/RamManager.c#L194-L226) 在 `GetEfiMemoryMap` 失败时可能释放未初始化的 `MemoryRange`。采用 [Project_LZRUS 的初始化先例](https://github.com/YashRana738/Project_LZRUS/blob/3dd0382f7c8385bcd29ecb508abd956322099f96/Silicon/Lzrus/LzrusPkg/Drivers/RamManagerDxe/RamManager.c#L189-L200)。
- [高通库第 8 行](https://github.com/hysonli1/UniXNU-uefi-dagu/blob/dbfb86c09ec253a61535ea4096abe8b4f164b510/Silicon/Qualcomm/QcomPkg/Library/RamManagerLib/RamManagerLib.inf#L8) 把查询注册为构造函数。[Mu 生成代码](https://github.com/microsoft/mu_basecore/blob/cfb93724a06ff86ff5ba971413368a7809ee42a5/BaseTools/Source/Python/AutoGen/GenC.py#L692-L695) 只断言构造状态，[驱动入口](https://github.com/microsoft/mu_basecore/blob/cfb93724a06ff86ff5ba971413368a7809ee42a5/MdePkg/Library/UefiDriverEntryPoint/DriverEntryPoint.c#L105-L123) 单独取得模块状态。补丁把两次协议查询移入 `GetUsableMemoryRanges`，仍在 EFI 快照前执行。查询失败由 `ManageRam` 直接返回，不留下全局分区缓冲。
- 协议的 32 位计数必须能装入库接口的 8 位计数，第二次返回数量不能大于已分配容量。映射前检查 EFI 描述符版本、步长、边界、排序和分区重叠。保留原始选区算法，只在协议可用范围内对 EFI 未覆盖的间隙调用 `MapMemoryRegion`。不写死 8 GiB 或 12 GiB 地址。

## 已实测的范围

从设备仓根目录运行。需要 Git、Python、上述板级源以及 [Mu_Basecore cfb93724](https://github.com/microsoft/mu_basecore/tree/cfb93724a06ff86ff5ba971413368a7809ee42a5) 的 `MdePkg/Include` 和 `MdeModulePkg/Include`。Windows 使用 Zig 0.15.2 的 `clang` 和 `lld-link`、MSVC x64 运行库与 Windows SDK。其他平台具备原生 Clang 和 ARM64 COFF 目标时可省略 `--zig`。

```powershell
python -B porting/macos27/experiments/ram_manager/verify.py --board ../uefi-dagu --mu ../mu_basecore --zig ../_tmp_test/toolchain/ziglang/zig.exe
```

2026-12-29，Windows x64、Python 3.14.4、Zig 0.15.2。原版编译触发未初始化诊断，模拟首次映射失败后仍尝试三段并返回成功。修改版两个 ARM64 COFF 翻译单元通过 `-Werror`。开关 DEBUG 各运行一遍 [宿主夹具](./ram_fixture.c)，通过 9,216 个逐页对照布局、重叠 EFI 描述符、255 个分区、65,537 个描述符、32 个拒绝和故障用例，以及三个不同映射位置的错误返回。测试跟踪每笔模拟池分配与释放。

## 待验证的范围

板级 [Advanced Logger 设置](https://github.com/hysonli1/UniXNU-uefi-dagu/blob/dbfb86c09ec253a61535ea4096abe8b4f164b510/Platforms/Xiaomi/daguPkg/dagu.dsc#L132-L190) 启用时，检索 `dagu RAM`。成功行报告协议分区数和映射前的 EFI 描述符数。失败行报告 `protocol`、`snapshot`、`validation` 或 `mapping` 阶段和 EFI 状态。[编号表](../trace_drivers.txt#L77) 中该 DXE 为 86 号。现场日志可见性、真实 12 GiB 内存图、可用容量和 XNU 交接仍需另外验证。

[底层映射操作](https://github.com/hysonli1/UniXNU-uefi-dagu/blob/dbfb86c09ec253a61535ea4096abe8b4f164b510/Silicon/Silicium/SiliciumPkg/Library/MemoryAllocationHelperLib/MemoryAllocationHelper.c#L66-L81) 可能已部分生效。补丁在首处错误后停止新增映射并返回原始状态，不回滚已执行的 GCD 或页表操作。DXE 调度器可能继续启动其他驱动。发生错误时不能把后续画面当作内存发现成功的证据。
