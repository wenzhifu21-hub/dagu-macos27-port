# dagu 的 USB 键鼠主机模式准备检查

**当前状态**　macOS 配置中的 `dagu-usb=1` 仍启动设备模式 CDC 调试串口。旧 Stage A 内核有 Apple 的 USB 主机和 HID 组件，dagu 尚未实现连接 DWC3 与 AppleUSBXHCI 的主机驱动。USB 键鼠、Hub、外置磁盘、供电和热插拔均未经实机验证。

## 在开发机复核

从设备仓根目录执行。脚本使用同级 `UniXNU/scripts/unixnu/devicetree.py` 读取两份保存的设备树，使用本仓 `scripts/dagu/macos27_fileset.py` 读取预链接内核。默认设备树目录为 `../uefi-dagu/Resources/DTBs`，也可用 `--dtb-dir` 指定含 `dagu.dtb` 和 `pipa.dtb` 的目录。

```powershell
python porting/macos27/test_usb_host.py
python porting/macos27/test_usb_host.py --candidate path/to/kernel.macho
```

第一条命令跳过内核检查。第二条命令还会核对 26C5035r 的实际类、符号和虚函数表。测试只读本地文件，反例只修改内存中的属性和符号查找结果，不连接设备，不访问寄存器，不切换 USB 角色。

本次复核使用交接包的旧 Stage A `kernel.macho`，SHA-256 为 `4d7feb38293795bf463d6fe443e13a82ebdd0060f09e8cb55adb02c94ac97697`。四项测试均通过。对新的完整构建须用其自身的 `kernel.macho` 再跑一次。

## 两块板的实测文件差异

两份输入来自 [UEFI 设备树目录](https://github.com/hysonli1/UniXNU-uefi-dagu/tree/dbfb86c09ec253a61535ea4096abe8b4f164b510/Resources/DTBs)。它们反映仓库中的板级描述。用户手中 12+512 GB 设备的实际 FDT、DTBO 和供电状态仍待核对。

| 从设备树读取的字段 | dagu | pipa |
| --- | --- | --- |
| USB0 基址、DWC3 中断、Apps SMMU | `0x0a600000`，SPI 133 / INTID 165，SID 0 | 相同 |
| FEMTO HS PHY 与 PM8150 电源 | `0x088e3000`，L5、L12、L2 | 相同 |
| HS 普通 / global 序列，按偏移 `0x6c, 0x70, 0x74` | `67 cf 73` / `fb cf 73` | `67 c8 73` / `fb c8 73` |
| QMP USB3/DP PHY 与 PM8150 电源 | `0x088e8000`，L18、L9 | 相同 |
| `qcom,qmp-phy-init-seq` | 148 组三元组 | 154 组三元组 |
| SS 偏移 `0x1214, 0x1d38, 0x1d6c` 的值 | `80 10 00` | `00 1f 11` |
| `qcom,force-gen1`、`snps,close-u1u2-function`、`usb3,eyegram-tuning` | 无 | 有 |
| PM8150B、Type-C、PD PHY | SID 2，`0x1500`、`0x1700` | 相同 |
| SMB5 VBUS/VCONN 与 Type-C 复用器 | GPIO74 高电平禁止 VBUS，FSA4480 在 I²C15 地址 `0x42` | 相同 |
| SMB5 输入限流 / 电池充电电流上限 / 浮充电压，单位 µA / µA / µV | 6200000 / 12400000 / 4500000 | 3000000 / 5900000 / 4470000 |

最后一行只用于识别充电配置差异，不能据此决定 OTG 输出电流。脚本按引用关系检查 PHY、稳压器、Type-C、VBUS、VCONN 和 GPIO，逐字节核对 QMP 有序序列的摘要。两板均声明安全 EUD。已有 [DaguUsbHw.h](../../package/drivers/Usb/DaguUsbHw.h) 明确禁止映射 `0x088e2000` 页面，应延续该限制。

## 26C5035r 的主机接口

旧内核包含 IOUSBHostFamily、AppleUSBXHCI、AppleUSBHub、AppleUSBHostCompositeDevice、IOUSBHostHIDDevice、IOHIDFamily、AppleHIDKeyboard。脚本固定七个组件的 LC_UUID，核对继承关系、虚函数表边界和关键方法。槽号从虚函数表地址点起以 0 计数。

| 类 | 实例字节 | 槽数 | 已核对的部分槽位 |
| --- | --- | --- | --- |
| AppleUSBHostController | `0x600` | 385 | 190 start、292 defaultPowerState、336 抽象 DMA 方法 |
| AppleUSBXHCI | `0xf88` | 427 | 336 getDMACommand、417–419 regRead、420–421 regWrite、426 executePendingCommands |

[pipa 构建脚本](https://github.com/DevEslam1/UniXNU-pipa-macos27/blob/5b8a73fbfd2bbbe1ad65adb14aa6dac64aab0e38/scripts/build-gop-legacy-display.py) 的头文件生成逻辑将基类大小写为 `0x8b8`。旧内核中，两个 MetaClass 构造函数 C1、C2 都把 `0x600` 作为实例大小传入 OSMetaClass。检查同时验证类名、调用目标和参数，拒绝套用 `0x8b8`。该差异本身不足以判断 pipa 子类在原板上的运行情况。

## 外接供电 Hub 的边界

外接电源只解决 Hub 下游的部分负载，不能保证上行端已经满足连接检测、数据角色和 VBUS 条件。普通自供电 Hub 可能仍要求主机提供上行 VBUS。带 PD 回充的扩展坞还需要正确协商，平板作为数据主机时可以是电源接收方。当前没有证据证明任一具体 Hub 与此移植组合安全可用，勿用 Y 线、强制升压或向上行端注入 5 V 试探。

[PipaUsbHost.cpp](https://github.com/DevEslam1/UniXNU-pipa-macos27/blob/5b8a73fbfd2bbbe1ad65adb14aa6dac64aab0e38/package/PipaUsbHost.cpp) 在定义 `NATIVE_LEGACY_MACOS` 时默认请求阶段 5。进入阶段 4 前会调用 `initVbusDisableGpio` 和 `usbh_ensure_typec_drp`。即使设置 `pipa-usb-vbus=0`，这些动作仍可能改变 GPIO 和 Type-C 角色。[sheng 的 QcomDwc3](https://github.com/UniXNU/QcomDwc3) 使用不同的 eUSB2 PHY、PM8550B 中继器、UCSI 与 SID，适合作为 IOKit 接入流程参考。

后续工作先明确 USB0 唯一所有者。CDC 控制器的端点、事件环、中断和 DMA 必须全部停稳，再考虑主机驱动接管。现有 `dagu-usb=2` 只记录交接意图。优先在宿主测试 CC 断连、反插、电源角色不确定、过流和回滚场景。首阶段仅评估 USB 2.0 键鼠，复用 dagu 的 Qcom 时钟、TLMM、SPMI 和 SMMU 管理，保留 DMA 隔离。实际供电、角色和热插拔测试需要另行确认以及具备电压、电流和方向观测能力的测试环境。
