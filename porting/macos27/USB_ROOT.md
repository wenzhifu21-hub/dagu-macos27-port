# dagu 外接 USB 根卷实验

**目前不能用外接盘启动。** 若让平板作为设备连接电脑，请参阅[Windows 供盘](WINDOWS_USB.md)。本页专指平板作为 USB 主机连接外置存储。 现已用模拟 USB 端点打通 BOT/SCSI 只读协议、块适配层和三卷验证。默认构建仍通过内置 UFS 查找独立的 `unixnu` 分区。这份实验没有接入启动流程，没有修改 UEFI、设备树、内核参数或分区。

## 为什么考虑外接盘

目标是把 macOS 的 OS、SystemOS 和 App 放在**独立的外接介质**上，保留 Android 的原有分区。现有主 GPT 备份里没有符合条件的 48 GiB 空间。Android 显示的可用容量属于它自己的文件系统。备份中 `vendor_boot_b` 的 `first_stage_ramdisk/fstab.qcom` 第 68 行为 `/data` 配置 F2FS、文件加密及元数据加密，并使用硬件封装密钥。这个证据只反映该备份的挂载配置，未检查当前运行系统。

[小米 17 的 iPadOS 项目](https://github.com/daisukiKaffuChino/UniXNU-pudding/blob/6571dfc1220614027e09e4a82239955628343cc5/scripts/pudding_ufs.c.txt#L4-L12)曾用 FIEMAP 记录固定文件的物理位置。仅有物理位置无法证明 dagu 在 XNU 下可以读到相同明文，也无法保证文件区段长期不变。本实验不读取 Android 文件或磁盘，不使用其空闲块。

[Yoga Slim 7x 的移植记录](https://github.com/ccmd16/UniXNU-yoga-slim7x/blob/2ad5ffd9a88fc9cc5e6eb3a124ef29a65edeb5f5/porting.toml)记载了同一版本 26C5035r 的外接根卷实机读盘结果。[其传输层](https://github.com/ccmd16/UniXNU-yoga-slim7x/blob/2ad5ffd9a88fc9cc5e6eb3a124ef29a65edeb5f5/package/yoga-usb/YogaUsbTransport.cpp#L96-L195)使用独占的轮询 xHCI 和 [USB 大容量存储 BOT 协议](https://github.com/ccmd16/UniXNU-yoga-slim7x/blob/2ad5ffd9a88fc9cc5e6eb3a124ef29a65edeb5f5/package/yoga-usb/usb_msc.c#L112-L163)，依赖该机右侧控制器与固件留下的 DMA 映射。此处独立实现了扇区转换和范围检查。没有引入该机的控制器代码、寄存器地址、日志或持久化写入。Yoga 的示例只接受 512 B 逻辑扇区，4096 B 是本适配层另外验证的情形。

## USB 大容量存储协议

[UsbBotReadOnly.h](../../package/drivers/UfsDisk/experimental/UsbBotReadOnly.h) 按 USB-IF《Universal Serial Bus Mass Storage Class Bulk-Only Transport》1.0 第 5、6 节及 SCSI SPC、SBC 的命令格式独立实现。仅接受大容量存储类、SCSI 透明命令集、BOT 协议（接口代码 `08/06/50`）的 LUN 0。当前不支持 UAS。

| 命令 | 操作码 | 用途 |
| --- | --- | --- |
| TEST UNIT READY | `00` | 初次检查介质是否就绪，无数据阶段 |
| REQUEST SENSE | `03` | 初次就绪检查返回命令失败时读取 18 字节固定格式错误信息。仅遇到 UNIT ATTENTION 时重试就绪检查一次 |
| READ CAPACITY(10) | `25` | 读取末扇区号和扇区大小，末扇区号为 `0xffffffff` 时停止 |
| READ(10) | `28` | 在已确认容量内读取最多 64 KiB，拒绝空请求和越界请求 |

主机仅通过 Bulk OUT 发送 31 字节命令块封装（CBW）。所有数据阶段均为 Bulk IN，最后接收 13 字节命令状态封装（CSW）。BOT 头部用小端序，SCSI 地址、数量和容量用大端序。接收时核对实际长度、签名、命令序号、剩余字节数和状态。没有通用 SCSI 命令入口或向介质发送数据的路径。

硬件驱动须先完成枚举，选择一个已核实为 Bulk IN 的端点和一个 Bulk OUT 端点，将地址及传输钩子填入 `UsbBotPipes`。通过 `bot.probe(pipes)` 后，将 `bot.source()` 交给 `UsbRootReader::open`。两个实例及端点上下文都必须在挂载期间保持有效。每次 `acquire` 必须独占整个命令事务并校验介质代号。`release` 结束时再次核对代号，即使不匹配也必须释放锁。控制器须在每次传输中处理断连、超时、DMA 缓冲区和缓存一致性。

读取时若遇到短包、超报、端点停顿、状态异常或换盘，协议层清零本次读缓冲区并永久停用该实例。若数据阶段提前结束，端点可能仍有待收的 CSW。本层不会自动重试或复位，控制器必须在重新使用前完成 BOT 复位恢复及重新识别。当前没有任何物理端点接入。

## 根卷区间与验证

[UsbRootReader.h](../../package/drivers/UfsDisk/experimental/UsbRootReader.h) 只依赖现有存储头文件和 VerifiedRoot。它只公开读取回调，没有写入、同步缓存、日志或擦除命令。后续硬件驱动必须满足以下约定。

1. 选择已确认身份的外接介质和独立连续区间。`open` 的起始扇区和扇区数以该介质报告的逻辑扇区为单位。起点须非零且按 4 KiB 对齐，长度须恰好为 48 GiB，沿用现有 [macParseLayout](../../package/drivers/UfsDisk/include/UfsMacWindows.h) 的格式约束。适配层不扫描 GPT，也不能替调用者判断介质身份。它不接受任意 FAT 文件路径。
2. `UsbReadSource` 包含介质代号、扇区大小、实际扇区总数和同步读取函数。只接受 512 或 4096 B 扇区，最多 4,294,967,295 个，拒绝超出 READ CAPACITY(10) 表达范围的设备。介质代号非零，每次重新枚举都要更新。后端必须串行化传输，前后核对代号，处理超时和移除，并将数据从自己的 DMA 缓冲区复制到稳定的 CPU 内存，再报告实际字节数。
3. 单线程在发布前打开一次。调用者提供独占的 4096 B 头部缓冲区。目录检查之前只读首块，之后仅允许读取六个区段中某一个的范围。拒绝跨区段读取、其他 LUN、目录重读、对齐空洞、Data 及日志区。每个请求最多 32 个 4 KiB 块，按最多 64 KiB 的后端请求拆分。末块超过实际长度的字节清零。
4. 介质读失败、长度不符或换盘时，当前块请求的缓冲区清零，读取器永久下线。调用方应放弃本次启动，不可切换到内置 UFS。签名和各块内容由原有 VerifiedRoot 路径另行校验。
5. `layout()` 返回的目录尚未认证。用同一个内核生命周期实例的 `usbRootRead4k<reader>` 读取三份策略以及后续系统块。必须先对三份策略逐一调用 `macOpenPolicy`，核对安装公钥、卷 UUID、镜像摘要与签名，再发布卷。应用层只能取得 `macReadVerified` 校验后的数据。保持 Data 为易失性内存写时复制，禁止持久化。

## 宿主复核

从设备仓根目录运行。需要同级 UniXNU 的 `kits/VerifiedRoot`、Python 的 `cryptography` 和 C/C++ 编译器。Windows 还需 MSVC x64、Windows SDK 和指向 Zig 可执行文件的 `ZIG`，或 PATH 中的 Zig。

```powershell
python package/drivers/UfsDisk/experimental/test_usb_root.py
python package/drivers/UfsDisk/experimental/test_usb_bot.py
```

[Python 测试程序](../../package/drivers/UfsDisk/experimental/test_usb_root.py) 在内存中生成临时密钥和三份签名策略，编译 [C++ 测试](../../package/drivers/UfsDisk/experimental/usb_root_host.cpp)、实际读取器及上游 VerifiedRoot。模拟设备只为前 7 MiB 分配测试内容，无需 48 GiB 空间。所有设备读由内存回调完成，未连接平板、外置盘或真实控制器。

两项 Windows x64 测试通过。两种扇区大小均覆盖靠近 32 位扇区上限的区间、128 KiB 请求分块、非整块尾部、越界和溢出、策略与系统块损坏、第二次传输短读或超报、I/O 失败及介质代号变化。512 B 模式还检查了起点未按 4 KiB 对齐的情形。

[BOT 测试](../../package/drivers/UfsDisk/experimental/test_usb_bot.py) 使用[模拟端点](../../package/drivers/UfsDisk/experimental/usb_bot_host.cpp)检查实际命令内容、字节序、方向和传输顺序。对两种扇区大小各注入 17 类故障，另测错误的接口和端点、介质未就绪、容量无效和越界。正常路径从 USB 报文一直验证到三份签名策略和三卷内容。另用 Zig Clang 将两份测试源码分别交叉编译为 arm64e Mach-O 目标文件，仅确认可编译，未链接或执行 XNU。

## 尚缺的硬件与内核工作

- 原始 dagu UEFI 包含 FAT、xHCI 和 USB 大容量存储模块。UniXNU 可以在 EFI 文件系统上查找启动配置，DarwinBoot 在 `ExitBootServices` 前加载引导文件。此后 EFI Block I/O 不可供 XNU 使用。固件能否实际枚举特定外接盘也待验证。
- 先依据 [USB 主机审计](USB_HOST.md)解决 Type-C 数据角色、VBUS、PHY、时钟、复位和 SMMU 隔离。选择单一的控制器所有者。轮询 xHCI、AppleUSBXHCI 和当前的 CDC 调试驱动不能同时接管 USB0。若用轮询方案，不能同时承诺 USB 键鼠或 Hub 支持。
- 还需实现 xHCI 枚举、批量端点传输、介质身份核对、DMA 隔离与一致性、复位恢复、超时与断连处理。硬件层要验证实际容量与读回数据、长时间稳定性和零介质写入。不得套用其他板的寄存器、电源参数或假定固件保留了 DMA 域。
- [DaguBoardInit.cpp](../../package/core/Board/DaguBoardInit.cpp) 在 L2 启动存储，L4 才进入 USB 调试。外接方案必须在选择根卷前独占主机控制器，并禁止后续 CDC 再次接管。[UfsBootstrap.cpp](../../package/drivers/UfsDisk/iokit/UfsBootstrap.cpp) 目前要求物理 UFS 初始化与内置 GPT，还关联显示扫描输出初始化。需拆分这些依赖，确保外接模式不会访问内置盘。
- [UfsMacVerified.cpp](../../package/drivers/UfsDisk/iokit/UfsMacVerified.cpp) 的策略读取和已验证块读取都直接引用 `halRead4k`。接入时要在两处绑定同一个外接读取器，保留现有三卷校验与最后发布 OS 卷的顺序，并单独核对启动参数、APFS 挂载、Data 和显示。当前尚无相应外接启动镜像或实机结果。
