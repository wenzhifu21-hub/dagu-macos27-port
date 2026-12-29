# dagu 的 macOS 27.3 触摸输入

这是针对 22081281AC 的驱动实验。宿主模型能检查 HID 消息和错误恢复。启动核缺少上游原生 arm64e 所要求的指针认证，尚未在平板上验证 WindowServer、坐标、手势和延迟。

| 内核参数 | 行为 |
| --- | --- |
| `dagu-touch=1` | 启用现有 HX83121A 驱动。macOS 默认把一个手指映射为绝对鼠标。 |
| `dagu-touch-flipy=0` | 关闭鼠标输出的 Y 翻转。直接触控始终使用面板原始方向。 |
| `dagu-touch-scroll=1` | 在鼠标模式下提供双指滚轮。 |
| `dagu-touch-direct=1` | 请求独立的十指触摸屏。板级启动行默认不含此参数。 |
| `dagu-pen-v2=1` | 当且仅当控制器使用 V2 格式时，试验独立的笔设备。默认关闭，可与鼠标或直接触控共存。 |

键盘、音量键、电源键和鼠标保留在主 HID 设备。只有直触实例启动成功，且它下面的事件服务发布了屏幕标识，才把新的手势交给直触实例。中途匹配到新服务时，原鼠标手势仍在鼠标设备上结束。原直触服务退出后，新服务会等全部手指抬起再接收下一次手势。报告失败时保留上次成功状态，沿用 [SPI 线程的抬起重试](DaguTouchRelease.h)。

## 与开源实现的对应关系

- [pipa 移植](https://github.com/7HE-W0R1D/UniXNU-pipa-macos27/blob/de805df2780dd0924fc9b055582ff31e22623b6a/package/PipaMacHidInput.cpp#L255-L296) 记录了首次发布时的 `displayUUID` 匹配时机。dagu 在调用 `IOHIDDevice::start` 之前安装通知，沿服务提供者链最多查找六级，只匹配本实例。不会重复注册主服务或改写其他 HID 设备。
- [GopFramebuffer](https://github.com/UniXNU/GopFramebuffer/blob/c24022f03d812b2d7637825fe3e91896d6bba100/NativeLegacyDisplay.cpp#L3860-L3926) 通过同一个容器标识生成 EDID 与 `IOMFBUUID`。触控不等待显示初始化，按同一规则在内存中得到字符串。缺少完整的 8 字节输入时双方都使用零。测试使用合成标识，驱动不打印标识。
- [小米设备树](https://github.com/MiCode/kernel_devicetree/blob/67080b597df1100b7813bcfc9cf80aa9bc05766d/qcom/dagu-sm8250.dtsi#L236-L254) 和 [Himax 驱动](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/2f4aa27840d3b7bb61454de676f044fa0dd942c1/drivers/input/touchscreen/hxchipset/himax_common.c#L2569-L2591) 对应 1600 × 2560 竖屏和每像素 8 个单位。原移植在右边缘和下边缘多接受 7 个单位，超出面板的值会截到末端。报告坐标为 0 到 32767。
- [共用描述符](DaguDigitizerDescriptor.h) 保留原 iPadOS 的第 3 号报告，十个手指各占六字节，另有报告号和接触数，共 62 字节。接触数包含本次抬起项。iPadOS 的边缘手势处理不参与 macOS 路径。

## 小米笔实验

[小米 V2 格式](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/2f4aa27840d3b7bb61454de676f044fa0dd942c1/drivers/input/touchscreen/hxchipset/himax_common.c#L2453-L2465) 和 [笔接触判断](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/2f4aa27840d3b7bb61454de676f044fa0dd942c1/drivers/input/touchscreen/hxchipset/himax_common.c#L2884-L2916) 是 [HxPen.h](HxPen.h) 的依据。小米的 [Touch_Pen_ENABLE 默认关闭](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/2f4aa27840d3b7bb61454de676f044fa0dd942c1/drivers/input/touchscreen/hxchipset/himax_common.c#L3378-L3383)。尚未确认固件交接后有笔数据，不能仅凭包长判断版本。该选项只解析已有的 68 字节包，不向控制器写入新的配置，不配对、不存储或发送笔标识。

只有 SPI 传输成功、包非全零、字节和校验通过且原始选择器为 0 或 15 时，才解释偏移 56 至 63 和第 64 字节低三位。先解析笔，再判断手指数。旧格式和 V2 的尾部定义不同，未确认时保持关闭。解析覆盖零手指、独立的笔尖接触标志、压感 0 到 4095、两个侧键和正负 60 度的倾角。无效样本不会单独触发按下。

参考 [pipa 的独立笔设备思路](https://github.com/7HE-W0R1D/UniXNU-pipa-macos27/blob/de805df2780dd0924fc9b055582ff31e22623b6a/package/PipaMacHidInput.cpp#L145-L160)，[dagu 报告](DaguMacPen.h) 使用第 5 号报告和独立的屏幕匹配。悬停和离开都用来结束笔迹，不移动鼠标。停止或总线故障后仅在原服务上重试抬笔，重连不重放原笔迹。未验证笔尖精度、悬停光标、掌触过滤、侧键在应用中的功能或真实压感曲线。

## 键盘盖

[Nanosic 803](cover/README.md) 的键盘与可选指针复用同一套 IOHIDDevice 类，各自使用独立实例。只有配件管理层确认连接并许可普通输入后才能创建。它们不绑定内建屏幕。实体配件管理层尚未接入，没有启用键盘盖的启动参数。主设备上的辅助功能组合键仍独立工作。

## 复验

Windows 上设置好 Zig 0.15.2、MSVC 和 Windows SDK 后，在设备仓根目录运行下列命令。最后一项需要同级的 UniXNU 及其 GopFramebuffer 子模块。

```powershell
python -B porting/macos27/run_windows_drivers.py
python -B package/drivers/Touch/tests/test_hid_model.py
python -B porting/macos27/experiments/test_macos_refresh.py
```

macOS 运行 `sh package/drivers/Touch/tests/run-host-tests.sh` 和上面最后一个 Python 脚本。宿主测试遍历 1,048,576 种触点集合变化。隔离进程用模拟的 IOKit 服务编译实际的 `DaguHidInput.cpp`，检查通知、注册、回退、抬起重试、按键和服务停止。屏幕测试将 4,096 组合成数据与应用本仓补丁后的实际显示函数比较。宿主替身无法确认系统驱动匹配或实际硬件响应。
