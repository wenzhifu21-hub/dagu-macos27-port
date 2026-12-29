# 07 诊断应用的只读虚拟机复现

[verify_vm.py](verify_vm.py) 在同一套 Windows x64 工具上串行运行两次。每次由 QEMU 通用 AArch64 EDK II 引导第六版固件里的原始 UniXNU 菜单，等待默认项自动进入诊断应用，读取完整的 CPU 和内存页，再等应用自行返回菜单。未连接平板。

## 从设备仓根目录运行

本地需备齐 Python 3.14、[QEMU Windows x64](https://qemu.weilnetz.de/w64/) 的 20261218 完整发行包（QEMU 11.2.0，保留同包 DLL 和 share 目录）、已核验的 52292869485 固件单包、07 应用及合成后的 Android 包。以下相对路径按本地布局举例。可以移动这些文件，脚本会先核对五个输入的 SHA-256，拒绝设备名、链接及非常规文件。请给系统临时目录预留至少 256 MiB，最大单台虚拟机配置 9216 MiB。

```powershell
$q = '../kernel-lab-20261229/qemu'
$d = '../../验收/20261229-07-CPU-MAP'
python -B porting/macos27/experiments/efi_probe/verify_vm.py `
  --qemu "$q/qemu-system-aarch64.exe" `
  --bios "$q/share/edk2-aarch64-code.fd" `
  --firmware-only ../../验收/52292869485-trace-envelope/boot.img `
  --efi "$d/PROBE.EFI" --boot "$d/boot.img"
if ($LASTEXITCODE -ne 0) { throw 'VM verification failed' }
```

正常运行约两分钟。固件检查消息在 stderr，两轮全部完成后 stdout 给出一份 JSON。每轮使用独立临时目录。QMP 只用子进程的标准输入输出管道，串口只写私有日志，不启用网络、主机设备映射、外部显示窗口或监听端口。脚本将已校验的 EDK II 复制到临时目录，避免 Windows QEMU 解析带中文的 `-bios` 路径失败。两盘都指定 `readonly=on`，QMP 再查两盘均为只读 raw，退出后复算两盘和固件副本的摘要并清理临时文件。

## 检查内容

1. 调用 [build.py](build.py) 检查 EFI 指令，再由 [pack.py](pack.py) 逐字节重建和比较 07 Android 包。按 GUID 在第六版固件里提取唯一的 UniXNU 应用及 PE32 节，放入临时第一盘 `EFI/BOOT/BOOTAA64.EFI`。第二盘直接使用从 07 包中解码的 FAT32，内含菜单配置和 `PROBE.EFI`。
2. 校验配置加载、第一次显示单项菜单、两秒超时选择、启动路径、八行基本页、二十行完整页、应用和菜单两次成功返回，以及菜单再次显示的严格顺序。使用 [read_report.py](read_report.py) 复算完整页 CRC32、寄存器字段、内存统计和排除范围。额外要求虚拟 CPU 型号、EL1、19.2 MHz、页支持和预期的可用内存窗口匹配。
3. 读取虚拟 GOP 画面。用固定应用内的 UniXNU 8×19 字模和串口文本独立重建 1280×800 RGB 画面，逐像素检查完整页。返回后再校验包含成功提示的整张菜单画面。没有将二进制截图保存在仓库。
4. 主机单调时钟每约 100 ms 采样。菜单至基本页和基本页至完整页各允许 1.5–10 秒，完整页至返回允许 43–55 秒，返回至菜单重显允许 0–5 秒。每轮独立设置 105 秒看门狗。超时、缺页、重复输出、错误页、返回不完整、帧不一致或虚拟机异常退出均失败。

## 离线复验记录

2026-12-29 在 `virt`、GICv3、单核 TCG、virtio GPU 和两个只读 virtio 块设备上复现。下表是两次独立启动的虚拟 CPU 和内存结果。计时按主机观察值取近似值。

| 虚拟 CPU | 内存 MiB | 地址/通用 PAuth | V6 可用 KiB | 排除槽 | CRC32 | 完整页持续时间 |
| --- | ---: | --- | ---: | ---: | --- | ---: |
| cortex-a55 | 9216 | NO / NO | 6291456 | 0 | `FBD6096F` | 约 45 秒 |
| max | 6144 | YES / YES | 4177896 | 1 | `80912ECA` | 约 45 秒 |

两个 CPU 都报告支持 4 KiB 和 16 KiB 页。另用原有虚拟串口样本做了 31 项日志和时序负对照，包括缺失菜单重显、提前返回、重复页、EFI 错误页、损坏 CRC 及重算 CRC 后仍违背约束的内存字段。

## 适用边界

此检查覆盖通用 EDK II 下的菜单、配置、EFI 应用和返回路径。小米引导器、板级 DXE、真实内存盘注册以及 XNU 都未在此测试中执行。表中的 CPU 能力和内存区域只适用于这两台虚拟机，不据此判断 dagu 硬件。

当前菜单检测到输入设备，返回后显示 `timeout -1 ms`。根据框架 `UniXNUPkg/Library/UniXNULib/Menu.c`，若没有输入设备，返回后会使用 `fallback_timeout`，当前配置为 3600 秒。届时可能再次进入应用。此路径未经过本轮计时测试。
