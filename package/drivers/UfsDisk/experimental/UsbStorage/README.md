# dagu 外接 USB 根卷选择实验

**当前不能从外接盘启动。** 本目录演示在主机已经枚举出 USB 磁盘的前提下，如何识别指定介质、只读定位 SHNGROOT v2，并把六个区间交给原有三卷校验流程。没有 `build.mk`，默认内核仍使用 UFS。测试只访问合成的内存介质，不修改平板或外接盘分区。

## 可复用的部分

| 依据 | 已确认的能力 | 仍需验证 |
| --- | --- | --- |
| dagu UEFI 的 `Platforms/Xiaomi/daguPkg/Include/DXE.inc` 第 46、80–85 行 | 包含 FAT、XhciPciEmulationDxe、XhciDxe、UsbBusDxe 和 UsbMassStorageDxe | 具体 Type-C 连接、供电与固件枚举 |
| UniXNU 的 `drivers/DarwinBoot/DarwinBootPkg/Driver/DarwinBoot.c` 第 1068–1083、1452 行 | 通过 EFI 文件系统读内核、ADT，随后退出启动服务 | XNU 必须自行接管 USB，退出后不能继续调用 EFI Block I/O |
| 26C5035r 的 `profiles/os/macos-27.3-26C5035r/profile.toml` 第 62 行与交接包旧 Stage A 内核 | 均包含 IOUSBHostFamily、AppleUSBXHCI、IOUSBMassStorageDriver、IOSCSIArchitectureModelFamily、IOSCSIBlockCommandsDevice、IOStorageFamily | 是否有板级控制器服务，能否及时匹配并只读访问 USB 磁盘 |
| [原有 BOT 及根卷读取器](../) | 已支持容量查询、只读 SCSI、512 B 和 4096 B 扇区转换，以及介质变化后停止读取 | 仍需提供真实的端点传输、DMA、超时和断连处理 |

[Yoga Slim 7x 的外接根卷](https://github.com/ccmd16/UniXNU-yoga-slim7x/blob/2ad5ffd9a88fc9cc5e6eb3a124ef29a65edeb5f5/package/yoga-usb/YogaUsbTransport.cpp)有独立的右侧控制器。dagu 的 USB0 同时承担当前的 CDC 调试。使用外盘时，平板应作为数据主机，**必须禁止 CDC 对同一控制器的接管**。由 Windows 主机经 CDC 供块属于另一种连接方式，不能与这套外盘方案同时使用。

## 读取约束

本实验选择一个原本已存在的 **48 GiB 连续外接分区**。这是沿用 [macParseLayout](../../include/UfsMacWindows.h) 的范围约定。不会从 Android 的空闲文件系统块中分配空间，也不提供制作介质或写盘命令。

1. 上层取得独占、已配置、直连的 USB 2.0 High Speed 设备。把设备描述符和完整配置描述符的稳定副本、实际长度、枚举代号与激活配置填入 `HsBotDevice`。当前只支持 18 字节设备描述符和 32 字节单接口配置，接口号和备用设置均为 0，类别为 `08/06/50`，Bulk IN/OUT 各一个，最大包 512 B。拒绝 UAS、Hub、多配置、复合设备和其他速率。主机控制器负责核实直连拓扑、供电预算和端点归属。
2. 调用方从独立的配置提供 `UsbDiskPin`，包括 VID/PID、逻辑扇区大小和总数、GPT 磁盘 GUID、分区实例 GUID、分区类型 GUID。三个 GUID 均使用磁盘原始字节序，即 Python 的 `uuid.UUID(...).bytes_le`。磁盘自报的标识只能避免误选，不能证明来源可信。不要从正在检测的盘上自动生成这些预期值。
3. `UsbStorage::openUsbRoot` 只允许尝试一次。传入同一枚举代号的 `UsbBotPipes`，真实控制器在每次命令前后检查代号并始终释放事务锁。调用方在内核栈外提供 40 KiB 的 `UsbGptWorkspace`，打开后即可回收。存储实例与传输上下文须一直有效，发生异常不能重试旧实例、换盘续读或改用内置 UFS。
4. 只检查标准保护 MBR、主备 GPT 1.0 头和两份各 128 × 128 B 的分区表。表位置由磁盘容量确定，核对两份头的 CRC、主备 LBA、表 CRC、逐字节一致性、分区边界、GUID 唯一性和区间重叠。只接受起点按 4096 B 对齐、长度符合约定的目标分区。当前要求标准 92 B 头和清零的保留区及空表项，其他合法但不符合此格式的 GPT 也会被拒绝。
5. 返回 `UsbProbe::Candidate` 只表示目录通过格式检查。将 `usbStorageRead4k<实例>` 同时用于策略暂存和块读取。保留 [UfsMacVerified.cpp](../../iokit/UfsMacVerified.cpp) 的策略内存只读保护、安装公钥、卷 UUID、固定摘要和三份 `macOpenPolicy` 校验。全部通过后才能发布三卷，每次读必须经过 `macReadVerified`。保持 Data 为易失性内存覆盖层。

## 复验

在设备仓根目录执行。宿主环境沿用 [现有 USB 实验](../../../../../porting/macos27/USB_ROOT.md) 的 Python、cryptography、C/C++ 编译器与同级 `UniXNU/kits/VerifiedRoot`。Windows 还需 MSVC、Windows SDK 和指向 Zig 的 `ZIG`。

```powershell
python -B package/drivers/UfsDisk/experimental/UsbStorage/tests/test_usb_storage.py
python -B package/drivers/UfsDisk/experimental/test_usb_bot.py
python -B package/drivers/UfsDisk/experimental/test_usb_root.py
```

Windows x64 下已用 Zig Clang 和 MSVC 运行以上测试。每种扇区大小各检查 22 类描述符错误、25 类 GPT 或介质参数错误、12 类读取失败或短读，并覆盖错盘、损坏的目录、三卷有效签名与内容读取、禁止读取 Data 和拔盘失效。模拟盘只提供 GPT 元数据和 7 MiB 测试内容。另用临时 C 字符串函数声明将宿主测试交叉编译为 arm64e Mach-O 对象，未链接 XNU 或在 ARM 上运行。

可选的组件检查接受本地内核或根目录含单个 `kernel.macho` 的 ZIP 文件。它检查 OS 配置、六个组件的 LC_UUID、类虚表与九个可执行方法的符号，其中包括 BOT 发送 CBW、传输数据和接收 CSW。

```powershell
python -B package/drivers/UfsDisk/experimental/UsbStorage/tests/check_usb_components.py path/to/kernel.macho
```

旧 Stage A 样本的 SHA-256 为 `4d7feb38293795bf463d6fe443e13a82ebdd0060f09e8cb55adb02c94ac97697`，组件检查通过。该结果不能证明 IOKit 成功匹配、控制器可用或系统已经挂载。

## 接入前的硬件与内核工作

- 依据 [dagu 主机审计](../../../../../porting/macos27/USB_HOST.md) 确认 Type-C 数据角色、VBUS、USB2 PHY、时钟、复位和 Apps SMMU 的 DMA 隔离。不能套用 pipa 的 PHY 序列、供电写入或固定 DMA 地址。
- 只能选择一个主机方案。独占轮询 xHCI 可为本实验提供 `UsbBotPipes`。走 AppleUSBXHCI 与苹果存储栈时，需独立的板级控制器适配、早期 IOKit 匹配、原始介质只读保护和代号管理，随后从只读块源调用 `locateUsbRoot` 与 `UsbRootReader`，不再并行发送本实验的 BOT 命令。
- [板级初始化](../../../../core/Board/DaguBoardInit.cpp) 在 L2 启动存储、L4 启动调试。外盘模式必须在 L2 之前选择唯一的主机方案，并禁止稍后的 CDC。[UfsBootstrap.cpp](../../iokit/UfsBootstrap.cpp) 的 UFS 初始化、扫描输出初始化和内置 GPT 查找需拆分。还需改接策略与数据读取，确保仅在三卷验证完成后最后发布 OS 卷。
- 真实启动仍需逐项确认零介质写入、读回正确性、掉线行为、内核根卷匹配、APFS 挂载和长时间供电稳定性。
