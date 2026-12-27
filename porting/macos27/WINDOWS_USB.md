# Windows 供盘的 dagu 临时引导实验

目标为小米平板 5 Pro 12.4（dagu、22081281AC），系统版本为 macOS 27.3（26C5035r）。电脑保管根盘，USB 线必须一直连着。此模式没有持久化 Data，不能独立离线启动。Android 仍占用原有分区。没有实机验证前不能认定可以进入桌面。本文不包含重启、引导或刷写指令。

## 可验证的构建链

源码使用相邻的设备仓、[UniXNU ccd2dc1](https://github.com/UniXNU/UniXNU/tree/ccd2dc1b4e25d518e007812f39ce375164c8cebe) 与 [dagu UEFI dbfb86c](https://github.com/hysonli1/UniXNU-uefi-dagu/tree/dbfb86c09ec253a61535ea4096abe8b4f164b510)。官方框架保持原样。以 [macOS 构建工作流](../../.github/workflows/macos27-build.yml) 为准。使用 GitHub 的 macOS 26 ARM64 环境做 Xcode 编译，Windows 本地做系统卷还原和镜像复验。

| 模式 | 构建与校验 |
|---|---|
| `[desktop]` | 同一台 Mac 编译 A650、Turnip、Metal，签名并检查运行包。启动菜单须同时出现 `dagu-gpu-start=1 dagu-metal=1 gpu-addon=1` |
| `[usb root]` | `DAGU_UFS_READ_ONLY=1`、`dagu-usb-root=1`、`dagu-usb=1`、`dagu-usb-id=apple`。专用串口取代普通诊断控制台。构建和回读时都要求内存启动版 UEFI |
| `[sealed boot]` | 在本仓指定分支首次 push 构建中，宿主测试、内核、固件、运行包、三卷认证、Data 和成品配对检查成功后才能加密。只交付 `boot.img.cms`，附件保留 1 天。文本诊断单独保存 |

这些标记属于本仓 CI。换收件人必须在自己的仓库使用自己的证书并更新指纹和目标仓限定。仓内 PEM 只有公开证书。收件私钥、设备资料、明文镜像、原始系统卷均不能提交。临时 Mac 上的每套系统卷签名密钥只用于同一次构建，和传输加密使用的证书无关。内核携带对应公钥和三份已签名的 544 字节公开头。Windows 复用这些签名，逐卷重算块摘要，不需要签名私钥。

## Windows 还原与复验

手动运行工作流时可通过 `desktop` 和 `usb_root` 分别选择桌面组件和内存固件。两项默认开启。手动运行只用于验证，不生成加密附件。

以下为设备仓根目录中的命令模板。要求 Python 3.11 以上、cryptography、OpenSSL 3、固定的相邻 UniXNU 及子模块。保持校验启用，工作目录使用本地普通目录。预留至少 60 GiB 临时空间。下载和解包使用苹果官方系统源及 [blacktop/ipsw 3.1.763](https://github.com/blacktop/ipsw/releases/tag/v3.1.763) 的 Windows x64 程序。压缩卷可能需要 PATH 中有 LZFSE 工具。脚本检查 ipsw.exe 摘要、ZIP 长度及 CRC、原盘大小、APFS 卷身份和 SHA-256。

```powershell
python scripts/dagu/fetch_windows_ipsw.py --jobs 8
python scripts/dagu/unpack_windows_ipsw.py --ipsw <ipsw.exe>
```

原盘在 `out/ipsw/26C5035r/raw-volumes`。同一版本已完整验证的原盘可以复用。可用 `--volume App`、`--volume SystemOS` 或 `--volume OS` 单独处理，最后再检查全部三个卷。

1. 在自己的构建记录中核实仓库、分支、提交和作业成功状态。只从该次运行提取名为 `dagu-sealed-boot-<运行号>` 的 ZIP。记录 GitHub 的 ZIP SHA-256，以及同一作业日志中 `boot.img.cms` 和 `boot.img` 两个摘要。不要使用压缩包自带的摘要。
2. 下列输出路径须全新且位于版本库外。使用本机收件密钥，不通过命令行传递其内容。工具拒绝多文件 ZIP、路径伪装、未知证书与算法、不正确的 GCM 标签和 Android 头。完成认证后才发布文件。
3. 先审计引导固件，再重建配对根盘，最后做一次独立的读回。任何一步失败应停止使用该批文件。不要对这份启动镜像重新生成另一套签名策略。

```powershell
python porting/macos27/receive_sealed_boot.py --archive <原始ZIP> --archive-sha256 <ZIP摘要> --sealed-sha256 <密文摘要> --boot-sha256 <启动摘要> --key <本机收件私钥路径> --output <新目录下的boot.img>
python porting/macos27/ram_firmware.py --boot <boot.img>
python porting/macos27/recover_signed_root.py --boot <boot.img> --boot-sha256 <启动摘要> --images out/ipsw/26C5035r/raw-volumes --output <新根盘目录>
python porting/macos27/serve_usb_root.py --boot <boot.img> --boot-sha256 <启动摘要> --root-dir <根盘目录> --root-sha256 <已验证根盘摘要>
```

最后一条默认只在 Windows 校验文件，不打开串口。用 `python porting/macos27/check_usb_roundtrip.py --root-dir <根盘目录> --root-sha256 <已验证根盘摘要> --zig <zig.exe>` 将正式 Python 供盘逻辑与 C++ 内核收包逻辑通过本机管道连接。该测试抽查六个区间及三份签名头，不能替代全盘验签或实机 USB 实验。配对检查还会解码 224 个 UNXNFAT1 块、解析 FAT 和启动菜单、检查内核入口、设备树、GPU 包、信任缓存、Data UUID、三卷公钥锚、签名、块摘要与整个根盘。对应的 `unixnu-root.img` 长 17,603,493,888 字节。它只包含系统和签名策略，没有 Android 分区表。切勿向 Android 整盘或其现有分区写入此文件。

### 通过 C 和 C++ 路径独立读完整盘

Windows x64 还可用 [verify_native_windows.py](verify_native_windows.py) 编译固定的 VerifiedRoot C 和设备的 C++ 存储读取器。需要 Zig、MSVC、Windows SDK、cffi、cryptography 和从同一份 FAT 取出的 `kernel.macho`。内核 SHA-256 以同一作业最后一条 `PASS final providers` 为准，整盘 SHA-256 取同一作业的 `root_sha256`。程序用模拟 GPT 和本机只读映射，通过生产代码逐块校验三份签名策略所覆盖的 4,263,936 个数据块，分别比对三卷摘要。此过程不装载系统卷，也不测试物理 UFS 或 USB。

```powershell
python porting/macos27/verify_native_windows.py --kernel <kernel.macho> --kernel-sha256 <内核摘要> --root-dir <根盘目录> --root-sha256 <整盘摘要>
```

## USB 工作方式和限制

加上 `--full-policies` 运行 `check_usb_roundtrip.py` 时，首次读取目录之后按内核顺序完整传输三份签名块表。26C5035r 的三份表占 33,315 个页面，分 1,042 次读取。连同六段边界与抽样测试共 1,072 次请求。该模式要求指定已经认证的真实根盘目录和摘要。

自动查找串口最多等待 300 秒。若同一标识出现多次、打开前端口变化或超时，主机终止此次服务。传输时标准错误流只记录目录和每个区段首次成功回应的时间、请求序号和累计进度。日志表示电脑已发送数据，不能证明平板已完成验签、挂载或桌面启动。

主机发送握手后等待首个完整请求的总时限为 135 秒，分段到达不会重置期限。没有请求或只接到部分请求就断开会报错并关闭串口。后续请求允许系统长时间空闲。设备端按 dagu 国行设备树设置高速 USB PHY 的三个参数。如果四秒内没有任何控制器事件，先确认控制器已停机，再允许一次 PHY 重新初始化。

检查启动运行包时，本机从每个可执行文件的主 CodeDirectory 读取 4 KiB 代码页摘要，逐页重算，再把全部 CDHash 与同次启动的 owner 模块逐一比对。此检查不替代 macOS 构建时对资源和特殊签名槽执行的 `codesign` 检查。

- [临时固件构建器](ram_firmware.py) 从一次性 UEFI 工作区的优先调度表和固件清单移除 UFS、SD、USB 大容量存储、分区扫描、DaguLog、MassStorage 与 FFU 入口，关闭日志文件同步。保留模拟 EFI 变量、内存盘、DiskIo、FAT 和引导器。原版 DaguLog 的日志缓冲区默认配置为零，移除驱动还能避免额外磁盘探测。构建结束恢复原文件。读取成品时解开 BootShim、UEFI FD 和 LZMA 固件卷，核对文件 GUID。此检查无法证明小米 ABL、基带及其他闭源固件的全部行为。
- [内核入口](../../package/drivers/UfsDisk/iokit/UfsBootstrap.cpp) 在原 UFS 初始化前选择专用 CDC。启动者需指定这个模式。读盘失败直接停止，禁止回退到 UFS。Windows 提供只读内容，内核按原有 VerifiedRoot 策略验签和逐块校验，三卷中 OS 最后发布。16 GiB 逻辑 Data 使用 512 MiB 易失写时复制预算，重启丢失，空间耗尽会出错。
- [协议](../../package/drivers/Usb/DaguUsbRoot.h) 在 CDC-ACM 上独占连接。Windows 发一次 8 字节 `DAGUHI01`，平板按小端 `<8sIIQ>` 请求 `DAGURD01`、从 1 递增的序号、1 至 32 页、相对根盘的首个 4 KiB 页号。返回原 24 字节请求及完整数据。只允许单个未完成请求，没有任意路径、写入、控制台或重启命令。传输异常、掉线或错误帧会使会话失效。
- **真实服务须事先确认。** 仅在受信的直接 USB 连接上使用。Windows 需 pyserial 3.5。显式追加 `--serve --wait-device` 才会等待唯一的 `05ac:8600`，或用 `--serve --port COMn` 明确指定。USB 标识不认证对方。串口对端可以读取整份签名系统盘，数据传输本身不加密，服务不提供其他文件。
- 必须先让主机完成验盘并显示等待串口，再考虑经确认的临时引导。内核等首次握手最多 120 秒，单次读超时 15 秒。传输受 DWC3、SMMU、Windows 驱动和单请求时延影响。电脑休眠或拔线会失去根盘。不要同时用串口终端发送文本命令。
- 若 USB 根盘无法认证或发布，存储入口会通知串口线程停止。临时模式下没有本机 macOS 恢复卷。进入 XNU 的 `IOSetRecoveryBoot` 时会报告故障，要求重启的分支触发内核 panic，不会在该函数里写恢复变量或无限等待 Apple NVRAM。此处理不保证自动回到 Android。
- 记录实际控制台、USB 枚举、第一条读请求、累计数据量、APFS 启动、WindowServer 和桌面证据。读到数据不能证明系统挂载成功。未经验证，勿将会话用于保存个人资料或登录账号。

外接 USB 磁盘是另一条尚未连通的路径，见[独立实验](../../package/drivers/UfsDisk/experimental/UsbStorage/README.md)。它要求平板切为 USB 主机，与本页电脑供盘的设备模式互斥。
