# dagu 12+512 GB 早期引导记录

## 首次临时引导

[完整构建 52112436143](https://github.com/wenzhifu21-hub/dagu-macos27-port/actions/runs/52112436143/job/161140387834) 使用 26C5035r、Stage B、A650 桌面运行包和只读 USB 根盘。2026-12-27 在 dagu、HyperOS OS2.0.10.0.ULZCNXM 上试了一次。Fastboot 的发送与启动请求都返回 OKAY。使用者看到 Fastboot 消失，过程像正常重启，随后回到 Android，没有看到其他界面。复核时 Android 已在原槽启动。按电脑时间和 Android uptime 推算，Android 内核在请求后约 15 秒开始运行。未观察到目标 CDC 串口或根盘请求，未确认 UEFI、XNU 或 macOS 启动。

这段时间短于配置的 30 秒菜单倒计时和 XNU 的 120 秒 USB 握手等待。菜单可能没有出现，时间本身不足以定位原因。[同机型的预览记录](https://github.com/Winmannp/dagu-unixnu-ipados-preview) 使用同版 UEFI 源码、Android v1 和 160 MiB 载荷进入过菜单。这里使用 224 MiB 逻辑 FAT、UNXNFAT1 压缩及不同的固件驱动列表。保留原版 DTB 哈希。静态 DTB 的 /chosen 中可能有旧地址，需要小米引导器在启动时正确交接实际内存盘。

## 诊断构建

[固件构建 52133813454](https://github.com/wenzhifu21-hub/dagu-macos27-port/actions/runs/52133813454/job/161206629778) 仅修改启动固件。它保留原 6 个必要组件并排除原 9 个存储或日志组件。诊断配置在 APRIORI 中将只读内存盘驱动安排在 PcdDxe 之后、ScmDxe 和 TzDxe 之前。后两者的依赖表达式包含 BlockIO，APRIORI 调度可能跳过这些依赖。构建后重新解开 FVMAIN，核对实际顺序。顺序本身不能证明设备上已安装协议。

根据 [dagu 屏幕实测](https://github.com/UniXNU/UniXNU/blob/ccd2dc1b4e25d518e007812f39ce375164c8cebe/docs/devices/dagu-moechan-x.md#L112-L138)，按 1600×2560、每行 6400 字节、基址 0x9C000000 绘制。SEC 只清除可见帧第 192 行及以下的区域，避开进度格、不可见空间及相邻的 dfps_data_region。后续显示初始化、菜单、引导图或重启仍会清屏。没拍到格子不能推断未进入固件。

按竖屏坐标，从左向右数。白格表示走到该处，带深色叉的彩色格表示对应检查报错。黑叉可能与稍后出现的白格共存。记录格子的位置、颜色及后续画面比单记总数更有用。

| 从 1 开始数 | 代码索引 | 所在位置 |
|---|---|---|
| 1 | 0 | BootShim 到达入口 |
| 2 | 1 | 到达跳转固件前的指令 |
| 3 | 2 | SEC 已关数据缓存。若串口初始化失败，改画叉 |
| 4 | 3 | 内存初始化 |
| 5 | 4 | PlatformPeim |
| 6 | 5 | 固件卷解压、准备加载 DXE，加载失败会改画叉 |
| 7 | 6 | 内存盘驱动入口 |
| 8 | 7 | 入口参数和设备树头检查 |
| 9 | 8 | 找到 initrd 且压缩盘布局可识别。走原始盘回退也会画叉 |
| 10 | 9 | 首块解压 |
| 11 | 10 | 安装 BlockIO 返回 |

即使 11 格全白，仍需依次核对 FAT 文件系统、UniXNU 菜单、DarwinBoot、XNU 输出、串口枚举、根盘握手、读盘、系统卷挂载及可交互桌面。主机写完握手、收到首个合法请求、完成首个应答分别记录，均不能单独证明挂载成功。

## 第二次临时引导与编号版改动

2026-12-28，52133813454 固件与原来的 224 MiB FAT 配对后，实机左侧短暂出现多个白格，随后回到原槽 Android。未能数清或确认是否有叉。Windows 没有观察到目标 CDC 或读盘请求。可确认执行过定制代码，不能据此推断已进入 DXE。供盘进程在 Android 返回后由主机关闭。

该固件仍包含依赖物理分区的 PILDxe 与 SPSSDxe。uefipil.cfg 的 AUTO 列表请求从分区加载 ABL，内存盘没有匹配的 GPT 句柄。PILDxe 有自动加载失败后停等的路径。SPSSDxe 还访问 spunvm。只在编号版中从 APRIORI 和固件文件列表去掉这两个客户端，保留 PILProxy、SCM、Tz、原有认证协议和只读启动盘。构建后要求精确匹配剩余 84 个 DXE 驱动与核心编入的 GUID 表。尚未证明这两个客户端导致了重启。

内存盘早于 RamManagerDxe。此时仅接受落在固件为该交接保留的 [0xA0000000, 0xBB000000) 内的设备树和载荷，先检验头和完整长度，再解引用。若本机实际地址不在这个窗口内，应取得运行时内存图，不能凭物理 RAM 总量猜测可访问范围。

编号版在屏幕中心显示两位数，下划线在下方。带叉表示该阶段返回了错误，后续仍可能继续。录像时请拍完整屏幕，保留最后几个数字和边缘的格子。编号与耗时是诊断专用，不能直接推算常规版本的启动时间。

| 编号 | 含义 |
|---|---|
| 01–05 | 平台初始化前、准备初始化内存、内存完成、平台 HOB 完成、准备载入 DXE |
| 06、07 | DXE 主函数和调度器 |
| 08、09 | 未知驱动、内存盘路径失败。后者结合边缘叉号看详细步骤 |
| 10–93 | [驱动编号表](trace_drivers.txt)。标记出现在加载前，顺序由固件调度，数字不一定递增。可用时由计时服务保留约 40 毫秒，遇到加载或启动错误则保留约 180 毫秒 |
| 94、95 | 架构协议检查、准备交给 BDS 启动管理器 |
| 96–98 | 控制台初始化前、初始化后、启动图之后 |
| 99 | 无法启动的回退路径，原固件在这里等待约 10 秒后请求关机 |

## 构建与本地复核

固件工作流用 [ram_firmware.py](../ram_firmware.py) 的 `--trace --build` 暂存 SEC 与内存盘驱动，`--trace-pack` 仅在打包期间暂存 BootShim。两次命令均以 `--` 分隔上游命令，退出后恢复原文件。`[firmware only] [trace boot] [sealed boot]` 仅在限定仓库和分支的首次推送运行，测试成功后可保留单独一份加密的 boot.img.cms 一天。该启动容器没有 RAM 盘，不能直接用于临时引导。

按 [Windows 接收说明](../WINDOWS_USB.md) 独立核对来源、分支、提交和三个摘要，接收这个空载荷容器时额外使用 `--trace-firmware`。不要覆盖原件。下列命令在设备仓根目录执行，变量分别指向本地原版、诊断容器、新文件及原版已认证的根盘目录。

```powershell
python porting/macos27/experiments/pair_trace_boot.py --original $original --original-sha256 $originalHash --firmware-only $envelope --firmware-sha256 $envelopeHash --output $paired
python porting/macos27/ram_firmware.py --trace --panel --boot $paired
python porting/macos27/windows_boot.py --boot $paired --root-dir $root
```

编号版编译时额外指定 `--panel-core` 和固定的 Mu_Basecore cfb9372 路径，回读时要求 `--panel`。旧的 52133813454 仅有白格，不使用这两个选项。每一步都需成功。配对程序要求两版 Android v1 头部的其他字段逐字节一致，保留原压缩 RAM 盘并重算标准内容 ID。配对报告的 kernel_sha256 指 Android 启动段，XNU 本身对应 windows_boot 报告的 payload_kernel_sha256。对照云端固件摘要和原内核摘要，再做原生逐块认证与只读供盘预检。这些命令不会打开串口、重启或改写设备。每次真机试验须单独获准。
