# macOS 27.3 首启 USB 诊断

以下说明适用于未指定 `dagu-usb-root=1` 的诊断模式。[Windows 只读供盘模式](../../../porting/macos27/WINDOWS_USB.md) 会独占串口，不能同时收发这些命令。

`UNIXNU_XNU_TARGET=macosx` 选择只读 CDC-ACM 控制台。默认板级参数为
`dagu-usb=1 dagu-usb-id=apple`，沿用 VID/PID `05ac:8600` 和 CDC 接口 0、1。
macOS 配置描述符为 75 字节，没有 usbmux 厂商接口。切换到 `dagu-usb-id=legacy`
只会更改 USB 标识和描述符，命令限制仍然生效。此路径尚无真机枚举结果。

若主机出现相应串口，可用 115200 8N1 打开。打开端口时没有自动输出。
输入小写 ASCII 命令，按回车发送。CR、LF、CRLF 均可。先发 `ping` 验证收发，
再发 `status` 和 `summary`。所有命令都不接受参数。

| 命令 | 回复 |
| --- | --- |
| `ping` | `pong` |
| `help`、`usb.help`、`features` | 支持的命令列表 |
| `status`、`info`、`uptime`、`usb`、`usb.status` | 构建标识 `DAGU_USB_MACOS_READ_ONLY_V1`、运行毫秒数、USB 配置、端点状态与事件计数 |
| `summary`、`stats` | 板级初始化、存储验证及 CPU 温度摘要 |

`hooks_ran` 后的 1 表示相应初始化钩子已返回。硬件能否使用还需另行验证。
存储阶段按 `ufs_classes`、`hal`、`geometry`、`layout_verified`、`published3`
依次检查。最后一项为 1 表示已发布三个存储设备，文件系统挂载状态仍显示
`mount=unknown`。`cpu_mC` 以千分之一摄氏度计，只接受 6500 毫秒以内、
介于 −40000 与 125000 之间的 `sensor.tsens.cpu` 样本，其他情况显示 `unknown`。

未列出的命令回复 `denied`。没有日志重放、截屏、任意文件或内存读取、充电控制、
调频、重启或关机接口。只读限制针对主机命令。启用诊断仍会配置 USB 控制器、
电源、时钟与 DMA。若 SMMU 未确认可使用这段物理内存，驱动会停止 USB 初始化。
因此看不到串口时，仅凭这一现象无法判断内核停在哪个阶段。

运行 `tests/run-host-tests.sh` 可检查命令、回复和 USB 描述符等逻辑。
其中 `readonly_cdc_test.cpp` 使用内存中的模拟状态，不访问平板。
