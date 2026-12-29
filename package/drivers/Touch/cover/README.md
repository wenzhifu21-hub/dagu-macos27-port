# dagu Nanosic 803 键盘与触控板的宿主模型

该目录只提供纯输入解析、通用 HID 编码和同步状态机。它不启动服务、不接触设备或总线，也不读写固件、处理配对或记录输入。所有测试数据由本目录源码合成。模块初始关闭，未验证实体键盘、macOS 事件路由或手势。请勿据此把键盘或触控板列为真机已支持。

## 证据与适用边界

小米的 [dagu 设备树](https://github.com/MiCode/kernel_devicetree/blob/67080b597df1100b7813bcfc9cf80aa9bc05766d/qcom/dagu-sm8250.dtsi#L60-L80) 标明 `nanosic,803`。它与屏幕的 Himax 触控控制器分属不同设备。[小米驱动会预先创建四个虚拟设备](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/2f4aa27840d3b7bb61454de676f044fa0dd942c1/drivers/input/keyboard/nanosic_driver/nano_input.c#L290-L314)，不能据此判断配件已连接，或断言每个键盘都带触控板。

[接收长度宏](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/2f4aa27840d3b7bb61454de676f044fa0dd942c1/drivers/input/keyboard/nanosic_driver/nano_macro.h#L37-L42) 为 **68 字节**，旁边的注释写 67。实际[接收处理](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/2f4aa27840d3b7bb61454de676f044fa0dd942c1/drivers/input/keyboard/nanosic_driver/nano_i2c.c#L376-L399) 使用数组大小。[外层解析](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/2f4aa27840d3b7bb61454de676f044fa0dd942c1/drivers/input/keyboard/nanosic_driver/nano_i2c.c#L249-L338) 从偏移 3 开始逐项分发输入报告。首字节必须是 `57`，第 3 字节只接受 `39`、`4A`、`5B`、`6C`，这里均为十六进制。第 2 字节不保存，不猜测序号重放规则，不推断第 3 字节与数量的关系。最多剩余 65 字节，故最多可放 13 个最短普通报告。这个数量是数组上限。

| 普通输入 | 包内长度 | 通用 HID 长度 | 已确认字段和本地限制 |
| --- | --- | --- | --- |
| [键盘 05](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/2f4aa27840d3b7bb61454de676f044fa0dd942c1/drivers/input/keyboard/nanosic_driver/nano_input.h#L7-L41) | 9 | 9 | 修饰键、零保留字节、6 个键位。只接受空位与 4–0xA4，拒绝错误码 1–3 和重复键。按键顺序改变不产生第二次按下。 |
| [消费键 06](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/2f4aa27840d3b7bb61454de676f044fa0dd942c1/drivers/input/keyboard/nanosic_driver/nano_input.h#L46-L59) | 5 | 3 | 小端 16 位单个 usage，0–0x380。线上的额外两字节用途不明，均为零才接收。 |
| [鼠标 02](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/2f4aa27840d3b7bb61454de676f044fa0dd942c1/drivers/input/keyboard/nanosic_driver/nano_input.h#L63-L92) | 8 | 8 | 五个按钮，三个保留位清零。X、Y 和滚轮均为小端有符号 16 位相对量。同值连续出现仍按各次位移处理。 |
| [触控板 19](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/2f4aa27840d3b7bb61454de676f044fa0dd942c1/drivers/input/keyboard/nanosic_driver/nano_input.h#L94-L237) | 21 | 21 | 两个按钮、三个 6 字节接触记录、一个计数字节。活动槽要求 tip、in range、confidence 三位均为 1，其他位为 0，接触号互异，X、Y 的逻辑上限是 2560 和 1600。只认全零空槽和与活动数一致的 0–3 计数。 |

上述长度均含报告 ID。小米的[正常输入分发](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/2f4aa27840d3b7bb61454de676f044fa0dd942c1/drivers/input/keyboard/nanosic_driver/nano_input.c#L79-L111) 使用四种 HID。消费键长度要区分控制器和接收端。触控板的计数域虽然声明上限 8，一个普通报告只有三个槽。没有可验证的 dagu 跨包格式，故拒绝更多接触、单独的非零抬起槽和带残留坐标的空槽。这可能过滤实体配件的扩展报告。接触号仅在当前触控序列中用于比较，不作持久标识。

[sheng 的 macOS 设备分工](https://github.com/UniXNU/UniXNU-sheng/blob/989cd27e39b52b74dad43d1f2b20541111d936ca/package/KeyboardCover.cpp#L395-L423) 允许键盘独立工作。这里借鉴该分工，保留通用 HID 接收端，不使用其他厂商的标识、私有报告或快捷键。其[触控板坐标与消费键大小](https://github.com/UniXNU/UniXNU-sheng/blob/989cd27e39b52b74dad43d1f2b20541111d936ca/package/Wn8030.h#L45-L55) 和 dagu 不同，未照搬。[间隔和距离阈值](https://github.com/UniXNU/UniXNU-sheng/blob/989cd27e39b52b74dad43d1f2b20541111d936ca/package/Wn8030.h#L165-L183) 与[断点判定](https://github.com/UniXNU/UniXNU-sheng/blob/989cd27e39b52b74dad43d1f2b20541111d936ca/package/Wn8030.c#L353-L379) 使用严格大于 60 毫秒且同接触号横纵位移绝对值之和大于 300。此处沿用为待验证策略，没有将 300 解释为像素或物理长度。正常静止的长按不会因时间流逝而释放。

## 接口

- [Nanosic803.h](Nanosic803.h) 为 C11 和 C++17 通用头。调用 `n803_decode(packet, length, complete, enabled, &batch)` 时，调用方必须已确认一次完整普通输入传输，短包不得补零。仅 `N803_OK` 交付有序结果。遇未知 ID 立即拒绝，不解析其载荷。遇零终止符后只允许零填充。已知报告即使被禁用也要校验边界和保留字段，故坏尾部不会放行有效前缀。`N803_NO_INPUT` 不提供任何事件。
- [Nanosic803Hid.h](Nanosic803Hid.h) 提供 `n803_hid_descriptor(port, channels)`、`n803_hid_encode(previous, record, out)` 和 `n803_pad_feature(0x19, out)`。后者只供触控板模式的 Contact Count Maximum 查询，返回包含 ID 的两字节 `19 03`。不实现 LED、背光或其他输出。
- [Nanosic803Stream.h](Nanosic803Stream.h) 提供单一串行调用者持有的 `N803Stream`，不含工作线程或定时器。内部只保留当前按下状态、触点、绑定与重试时刻，不缓存报文历史。使用单调时间，单位为毫秒。

| 接收端 | 通道 | 输入 |
| --- | --- | --- |
| `N803Port::Keyboard` | `N803_KEYS` 和/或 `N803_CONSUMER` | 一个通用键盘与消费键设备，按所选通道交付 05、06。 |
| `N803Port::Pointer` | `N803_PAD` 或 `N803_MOUSE` | 独立的通用 Touch Pad 或相对鼠标设备。两种模式互斥，避免同一动作产生两次指针输入。 |

两个端点使用不同且非零的 64 位接收服务编号。未绑定任一端时不会交付事件。调用方提供同步回调 `INT32 send(N803Port port, UINT64 service, const UINT8 *bytes, UINT32 length)`。回调必须在实际提交时核对端点与当前服务，成功返回零。字节只在回调期间有效，不得保留，也不能从回调重入状态机。

### 生命周期与失败恢复

1. 调用 `bind(port, service, channels)`。相同绑定可重复确认。已有绑定不能被另一编号覆盖。每个通道都要先收到自己的明确中性报告才能接收按下。首次连接或唤醒时已按住的键会被忽略，直到松开后再次按下。如果配件从不发送初始中性帧，首次实际按下也可能被忽略。
2. 在开始接收前读取 `generation()`，把该值与本次输入一同传给 `receive(generation, nowMs, packet, length, complete, send)`。旧代次、挂起期间和未绑定的输入均被拒绝。代次只能区分开始接收时已经排队的操作，调用者还须清空旧传输队列。返回假时禁止重放原包。返回真也可能没有新事件，例如稳定长按或等待中性帧。
3. 缺席的类别不释放其他类别。同一包中的按下与松开按顺序处理。触点替换时先发原位置的抬起，再启用新触点，保留仍连续的其他触点。输出报告用 `04` 表示可信的离开，计数包含该次抬起。此输出约定与保守的输入空槽检查分开。尚未在 macOS 触控板驱动上验证该约定。
4. 明确传输故障调用 `fault(nowMs, send)`。无效完整包或不完整传输也会触发清理。只向原接收端释放仍按下的控制项。普通发送失败时阻塞对应通道，`pending()` 给出位图。调用者须在输入静默、挂起或重试期间继续调用 `tick(nowMs, send)`。同一通道重试间隔至少 8 毫秒，重试只发送中性或抬起报告，不重放位移或按下。清理完成后须等下一次中性输入才能恢复该通道。
5. 在接收端仍存活时调用 `suspend(nowMs, send)`，停止新输入并清理持有状态。待重试结束才允许 `resume()`。已消失的服务用 `detach(port, service)` 清理对应端点，再按新编号绑定。旧端点未完成的抬起不会转交新端点。调用者应在串行上下文中处理热插拔、恢复与服务终止，不在回调中改变绑定。

## 复验

从设备仓根目录运行下列命令。macOS 需要 Xcode 命令行工具，Linux 需要 Clang 及可用的 ASan、UBSan 运行库。可用环境变量 `CC`、`CXX` 指定编译器。

```sh
sh package/drivers/Touch/cover/run-host-tests.sh
```

脚本在临时目录构建 [C11 解析测试](test_nanosic803.c) 与 [C++17 状态机测试](cover_stream_test.cpp)，并分别检查 freestanding 语法。Windows 的对应编译单元相同，包含目录至少提供 `package/core/Common` 中的 `types.h`。C++ 编译不需要 RTTI 或异常。测试包括全部 16 位坐标、滚轮及消费键范围，所有可达截断位置，1,764 对三触点以内的集合变换，60 毫秒与 300 计数边界，半途失败、断开、挂起、重绑和中性重试。这里只验证宿主模型，不声称支持实体触控板手势。
