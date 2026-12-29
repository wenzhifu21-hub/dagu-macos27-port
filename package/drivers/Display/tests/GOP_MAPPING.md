# dagu 的 macOS GOP 映射检查

[dagu 的显示架构说明](https://github.com/hysonli1/UniXNU-dagu/blob/main/package/drivers/Display/ARCHITECTURE.md#L53-L69)
描述了固件显示模式和 IOSurface 的校验。本仓的 macOS 27.3 默认从 IOSurface 做 CPU 拷贝。
固件帧和源表面分别校验，允许源表面有独立的行距、填充或 RGhA 像素。

- 1600 × 2560、每行 6400 字节的 GOP 帧占 16,384,000 字节。把宽高互换并改为每行
  10240 字节，总长度不变。旧回调只报警告，还会把诊断绘图地址换成新映射。
- [DaguGopMapping.h](../DaguGopMapping.h) 在收窄类型前检查固件物理地址、宽高、行距、对齐和地址范围。
  允许 4 字节对齐的行尾填充。首像素偏移须为零，显式容量须容纳完整一帧。后续映射必须符合原物理范围、宽高和精确长度。
- [组件补丁](../../../../patches/dagu-display-macos27-optional.patch) 在写入显示尺寸前检查候选映射。
  默认表面就绪后才替换原映射。每次写 GOP 时检查当前控制台行距与已映射帧的长度是否一致。
- [板级回调](../DaguDisplayGlue.cpp) 只在成功帧内借用当前映射。macOS 的 HUD、像素采样和
  诊断色带不会缓存这个地址。静止桌面修改 HUD 开关或位置要等下一帧才可见。
  iPadOS 保留原来的三参数回调。macOS 的四参数板级回调使用独立符号，不新增虚函数或实例字段。

## 在设备仓根目录复测

在 macOS 或 Linux 用 Clang 验证纯几何和显示计数器。第二条命令另需相邻的
UniXNU 仓及其 GopFramebuffer 子模块，也可传入 `--gop <组件目录>`。

```sh
sh package/drivers/Display/tests/run-host-tests.sh
python -B package/drivers/Display/tests/test_gop_lifetime.py
```

在 Windows 安装 MSVC x64 工具、Windows SDK 和 Zig 0.15.2，并将 `ZIG` 设为 zig.exe 的完整路径。

```powershell
python -B porting/macos27/run_windows_drivers.py
python -B package/drivers/Display/tests/test_gop_lifetime.py
```

生命周期测试只对临时副本应用补丁，直接抽取组件启动代码和板级回调，模拟 IOKit 对象。
覆盖 12 条失败路径、成功替换、HUD、色带和释放后的空映射。Windows 上交叉编译
arm64e 测试对象并执行 x64 UBSan 测试。宿主通过不能证明真机显示、帧率、GPU 同步或休眠唤醒。
