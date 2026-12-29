# dagu 双 KTZ8866 背光

[build.mk](../build.mk) 仅在 macOS 使用 `DAGU_MACOS27_BACKLIGHT=1`。
[启动入口](../DaguBacklightProbe.cpp) 仍要求 `backlight=1`。
macOS 的默认参数不启用背光。iPadOS 保留原有驱动、渐变和单控制器回退。

## 硬件依据

- 小米的 [dagu 设备树](https://github.com/MiCode/kernel_devicetree/blob/67080b597df1100b7813bcfc9cf80aa9bc05766d/qcom/dagu-sm8250.dtsi#L257-L277)
  将 A、B 分别接至 SE11 和 SE9，地址均为 `0x11`，共用高有效的 GPIO 139。
  [Kona 总线说明](https://github.com/MiCode/kernel_devicetree/blob/67080b597df1100b7813bcfc9cf80aa9bc05766d/qcom/kona-qupv3.dtsi#L532-L589)
  对应 A 的 `0xa8c000` 和 B 的 `0xa84000`。
- [L81A 面板配置](https://github.com/MiCode/kernel_devicetree/blob/67080b597df1100b7813bcfc9cf80aa9bc05766d/qcom/xiaomi-sm8250-common.dtsi#L512-L522)
  指定 WLED、最小非零亮度 2、最大 2047、初始 307。
  [Linux 驱动](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/2f4aa27840d3b7bb61454de676f044fa0dd942c1/drivers/video/backlight/dualktz8866.c#L224-L260)
  通过 [亮度表](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/2f4aa27840d3b7bb61454de676f044fa0dd942c1/include/linux/platform_data/dualktz8866.h#L93)
  将滑块映射为 11 位硬件值。按 A 后 B 写入，每颗芯片依次写 0x08、0x04、0x05。
  读回按写入格式组合为 `(MSB << 3) | (LSB & 7)`。
- 小米的 [DSI 关屏和恢复流程](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/2f4aa27840d3b7bb61454de676f044fa0dd942c1/techpack/display/msm/dsi/dsi_panel.c#L913-L968)
  还使用面板插黑命令。这里仅涉及背光，未移植 DSI 命令，也不切换面板偏压、重置 GPIO 或改写限流寄存器。

## macOS 故障处理

[底层驱动](../DualKtz8866.cpp) 先确认时钟投票，预置高电平，再配置 HWEN 为输出，等待 5 ms 后读两路亮度。
启动不写亮度。两路一致才按最接近的表项估计滑块位置。多项映射到同一码值时无法还原唯一的历史滑块值。

[工作队列](../DaguBacklightWork.h) 串行处理滑块、监控、合盖和显示恢复。监控写成功表示请求入队。
读取 `disp.bl.level` 时只返回已确认的两路结果，读写异常时报告不可用。熄屏和合盖优先，
即使一颗芯片无法初始化，另一颗仍会收到关闭请求。未确认的唤醒会尽力关回原先熄灭的背光。

首次失败后等待 20 ms 和 80 ms 各重试一次。若最后一次仍失败，停止自动轮询，
等下一次有效请求再尝试。两条物理总线无法原子更新，持续故障仍可能造成两侧亮度不同。
合盖期间的新请求只更新开盖目标。渐暗关屏不覆盖恢复值，明确请求显示恢复且没有历史非零值时才回退至 307。

## 复测

从设备仓根目录运行。Windows 需设置 `ZIG`，安装 MSVC 和 Windows SDK。

```powershell
python -B porting/macos27/run_windows_drivers.py
```

macOS 或 Linux 使用 Clang 和 ASan、UBSan。仓库的设备检查脚本也会发现本套件。

```sh
sh package/drivers/Backlight/tests/run-host-tests.sh
```

[宿主测试](backlight_host_test.cpp) 直接编译驱动及工作队列，模拟 GPIO、时钟和 I²C，
覆盖全部 2048 级、初始状态反解、单侧缺失、各字节失败、写入未生效、读回错误、
重试上限、合盖和并发熄屏、渐变中断和恢复。它不能验证真实电源时序、显示面板、光学亮度或 IOKit 调度。
