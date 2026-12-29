# dagu Nanosic 803 键盘与触控板输入

该目录提供普通输入的单次 I²C 读取、解析、通用 HID 编码、同步状态机和可选 macOS 接收端。默认关闭。没有创建线程或定时器，不配置硬件，不记录输入。测试仅用合成数据和模拟服务。实体配件管理层尚未接入，实体键盘、macOS 事件路由和触控板手势尚未验证。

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

### 一次普通输入读取

[小米 dagu 驱动的地址](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/2f4aa27840d3b7bb61454de676f044fa0dd942c1/drivers/input/keyboard/nanosic_driver/nano_i2c.c#L31)和[两段式读取](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/2f4aa27840d3b7bb61454de676f044fa0dd942c1/drivers/input/keyboard/nanosic_driver/nano_i2c.c#L157-L201)对应同一个 7 位地址 `0x4C`。在一次上锁的 GENI 事务内先发单字节 `0x4C`，保持总线并以重复起始读回 68 字节。[Nanosic803Bus.h](Nanosic803Bus.h) 只提供这一种固定读取，调用者不能指定地址、命令或长度。它不处理配对、身份、认证、维护、控制和电源管理。

调用方须持有已经初始化且在本次同步读取期间持续有效的 `QcomGeniI2cBus`。由同一串行上下文管理绑定、读取和挂起。只在上层独立确认配件已连接且允许普通输入时安排读取。记录排队时的代次，并在执行前核对当前许可。不要在中断上下文或持有该总线锁时调用。

```cpp
// queuedGeneration came from stream.generation() when the work was queued.
N803InputPermit permit{queuedGeneration, connected, ordinaryInputAllowed};
N803ReadResult result = N803InputBus::read(bus, stream, permit, nowMs, send);
```

| 结果 | 调用者应如何处理 |
| --- | --- |
| `Skipped` | 没有访问总线。默认无许可、未连接、休眠、无绑定、重入或旧代次均跳过。连接或许可撤销时，由上层执行下文的挂起与解绑流程，不能只停止读取。 |
| `TransportError` | 总线不可用或读取失败。已按当前代次清理已有按下状态，继续服务待重试的释放。 |
| `Rejected` | 完成时代次或许可已变、整包校验不通过或投递失败。过期结果不碰新绑定。不得重放报文。 |
| `Accepted` | 完整传输已处理，允许没有新事件。 |

读取结束后再次核对代次与许可，再把完整报文交给状态机。原始字节只在本次调用的栈上存在，返回时清零。总线是否收到足够字节由 [GENI I²C 状态机](../../../soc/Qcom/geni/QcomGeniI2c.c) 在锁内按 FIFO 字数和末字有效字节数判断。适配器只使用 [同步事务](../../../soc/Qcom/geni/QcomGeniI2cBus.cpp) 返回码，避免在解锁后误用下一笔事务的计数。

### 生命周期与失败恢复

1. 调用 `bind(port, service, channels)`。相同绑定可重复确认。已有绑定不能被另一编号覆盖。每个通道都要先收到自己的明确中性报告才能接收按下。首次连接或唤醒时已按住的键会被忽略，直到松开后再次按下。如果配件从不发送初始中性帧，首次实际按下也可能被忽略。
2. 在开始接收前读取 `generation()`，把该值与本次输入一同传给 `receive(generation, nowMs, packet, length, complete, send)`。旧代次、挂起期间和未绑定的输入均被拒绝。代次只能区分开始接收时已经排队的操作，调用者还须清空旧传输队列。返回假时禁止重放原包。返回真也可能没有新事件，例如稳定长按或等待中性帧。
3. 缺席的类别不释放其他类别。同一包中的按下与松开按顺序处理。触点替换时先发原位置的抬起，再启用新触点，保留仍连续的其他触点。输出报告用 `04` 表示可信的离开，计数包含该次抬起。此输出约定与保守的输入空槽检查分开。尚未在 macOS 触控板驱动上验证该约定。
4. 明确传输故障调用 `fault(nowMs, send)`。无效完整包或不完整传输也会触发清理。只向原接收端释放仍按下的控制项。普通发送失败时阻塞对应通道，`pending()` 给出位图。调用者须在输入静默、挂起或重试期间继续调用 `tick(nowMs, send)`。同一通道重试间隔至少 8 毫秒，重试只发送中性或抬起报告，不重放位移或按下。清理完成后须等下一次中性输入才能恢复该通道。
5. 在接收端仍存活时调用 `suspend(nowMs, send)`，停止新输入并清理持有状态。待重试结束才允许 `resume()`。已消失的服务用 `detach(port, service)` 清理对应端点，再按新编号绑定。旧端点未完成的抬起不会转交新端点。调用者应在串行上下文中处理热插拔、恢复与服务终止，不在回调中改变绑定。

## macOS 接收端

[N803HidSession](Nanosic803Session.h) 由串行配件管理线程持有。[DaguHidInput.cpp](../DaguHidInput.cpp) 提供实际 IOHIDDevice 实例，复用已有元类，键盘盖与触屏互不依赖。管理线程必须在每次调用期间持有设备和总线，并串行处理连接、普通输入许可与睡眠状态。此接口没有接收任意字节的入口。

1. `N803Link` 默认为未连接、无许可、未唤醒。连接时由管理层给出本次连接唯一的非零编号、普通输入许可和 `N803_OFF`、`N803_MOUSE` 或 `N803_PAD` 三选一的指针模式。编号仅用于本次会话。切勿从 HID 节点存在推断许可。
2. 以 `queued=0` 调用 `service(provider, bus, link, nowMs)` 完成生命周期更新。只有有效的提供方、已准备的总线、已连接、许可和清醒状态同时成立，才能发布键盘和可选指针。指针发布失败时键盘仍可工作。两个实例不声明内建或显示集成属性。仅接收自己下游的事件服务，终止通知只清除相符的编号。
3. 收到普通输入通知时保存 `generation()`，线程处理时带回该值作为第五个参数，其他参数使用当前值。读取前和实际提交时分别检查绑定，旧工作不能重建服务。遇到未绑定、绑定变化或挂起则跳过。排队、清空积压通知和检测真实连接仍由上层负责。
4. 睡眠或总线不可用时暂停新输入，继续重试释放。断开、撤销许可、切换连接编号或指针模式时，待所有释放完成后异步终止 HID 实例。若 `closed()` 尚未成立，以空的 `N803Link` 继续处理，直到可以安全销毁会话。新连接必须重新收到各通道的中性帧。不要在中断上下文、总线锁或 HID 工作循环内调用。

触控板同步 `getReport` 只处理 Feature 类型、低八位 ID 为 `19` 的最大触点查询。返回 `19 03`，短缓冲区、短写和无法缩短的过长缓冲区会报错。其他请求交由父类。依据 Apple 的 [IOHIDFamily 异步处理](https://github.com/apple-oss-distributions/IOHIDFamily/blob/main/IOHIDFamily/IOHIDDevice.cpp#L2195-L2215) 与[特性查询](https://github.com/apple-oss-distributions/IOHIDFamily/blob/main/IOHIDFamily/IOHIDDevice.cpp#L2705-L2725)，保留异步入口。以 26C5035r 实际内核的 334 个虚表槽及其类型校验值为准。Stage B 的 `--cover-hid` 检查要求第 286 槽为本地同步实现，第 297 槽仍指向父类异步实现。

## 复验

从设备仓根目录运行下列命令。macOS 需要 Xcode 命令行工具，Linux 需要 Clang 及可用的 ASan、UBSan 运行库。可用环境变量 `CC`、`CXX` 指定编译器。

```sh
sh package/drivers/Touch/cover/run-host-tests.sh
python3 -B package/drivers/Touch/tests/test_hid_model.py
```

脚本在临时目录构建 [C11 解析测试](test_nanosic803.c)、[C++17 状态机测试](cover_stream_test.cpp) 与 [GENI 总线测试](cover_bus_test.cpp)，并分别检查 freestanding 语法。前两组测试包括全部 16 位坐标、滚轮及消费键范围，所有可达截断位置，1,764 对三触点以内的集合变换，60 毫秒与 300 计数边界，半途失败、断开、挂起、重绑和中性重试。

总线测试链接实际的 `QcomGeniSe.c`、`QcomGeniI2c.c` 和 `QcomGeniI2cBus.cpp`，仅用模拟寄存器替代外设。在每批 1–16 个 FIFO 字下逐个验证 0–67 字节的短包。另测完整包、末字有效位异常、超长、负应答、取消、超时中止、读取中换绑、交付重入和中性重试。Windows 使用同样的 C11 和 C++17 编译单元，包含目录为 `package/core/Common`、`package/core/Common/mmio` 和 `package/soc/Qcom`，C++ 不需要 RTTI 或异常。
