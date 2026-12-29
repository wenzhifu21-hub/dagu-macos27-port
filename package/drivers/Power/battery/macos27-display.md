# dagu 的 macOS 电量显示

Power 模块仅在 macOS 构建中启用 `DAGU_MACOS27_BATTERY_DISPLAY=1`。本改动只处理 `DaguPowerSource` 向系统发布的数据。iPadOS 保留原发布顺序和属性类型，电量计采样、电流正负号、温度采集和充电控制均保持原样。

- 第一次收到两颗 BQ27Z561 的有效合并样本时，先调用 `updateStatus()`，确认 IORegistry 有安装标志和两个容量键，再注册服务。注册前若只有单侧计量，电池图标可能暂时缺席。
- 已注册后，若单侧或双侧失联，保留上次整包百分比、容量和电流，设置 `CapacityEstimated=true` 和未知剩余时间 `0xffff`。外接电源状态仍可更新。完整样本恢复后解除估计标志。长时间失联时保留值会过时，菜单栏是否提示估计状态仍需实机验证。
- `FullyCharged` 与 `AppleRawExternalConnected` 发布为布尔对象。`Amperage` 取平均电流，`InstantAmperage` 取瞬时电流，两者单位均为 mA。沿用现有百分比和原始 mAh 字段，不推算另一半容量。

在仓库根目录运行 `python package/drivers/Power/battery/tests/run-power-source-tests.py`。Windows 需要 MSVC x64、Windows SDK 和指向 Zig 可执行文件的 `ZIG`，使用 UBSan 陷阱模式。macOS 或 Linux 默认使用 Clang、ASan 和 UBSan。现有 `tests/run-host-tests.sh` 也包含这两套发布测试。

测试直接编译 `source/DaguPowerSource.cpp`，使用合成样本和内存中的 IOKit 替身，覆盖首次发布失败与重试、外接时电量上升、双计掉线与恢复和 iPadOS 回归。宿主测试无法验证实际菜单栏、续航估算精度或物理电流方向。

依据包括 [Apple 的首次发布顺序](https://github.com/apple-oss-distributions/PowerManagement/blob/d415e45501842834a280930c3eed9186544a67f0/AppleSmartBatteryManager/AppleSmartBattery.cpp#L1150-L1153)、[平均与瞬时电流](https://github.com/apple-oss-distributions/PowerManagement/blob/d415e45501842834a280930c3eed9186544a67f0/AppleSmartBatteryManager/AppleSmartBattery.cpp#L1483-L1491)、[ARM macOS 的布尔读取](https://github.com/apple-oss-distributions/PowerManagement/blob/d415e45501842834a280930c3eed9186544a67f0/pmconfigd/BatteryTimeRemaining.m#L564-L569)、[电量上升条件](https://github.com/apple-oss-distributions/PowerManagement/blob/d415e45501842834a280930c3eed9186544a67f0/pmconfigd/BatteryTimeRemaining.m#L1587-L1593)、[pipa 的发布流程](https://github.com/7HE-W0R1D/UniXNU-pipa-macos27/blob/main/package/NativeBattery.cpp#L454-L455)、[dagu 上游的布尔处理](https://github.com/hysonli1/UniXNU-dagu/blob/main/package/drivers/Power/battery/source/DaguPowerSource.cpp#L297-L305)和[小米的双计设备树](https://github.com/MiCode/kernel_devicetree/blob/dagu-s-oss/qcom/dagu-sm8250.dtsi#L584-L617)。
