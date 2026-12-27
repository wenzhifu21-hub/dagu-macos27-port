# dagu ADSP 与 SLPI 固件离线预检

临时 USB 启动在 [UfsBootstrap.cpp](../../../package/drivers/UfsDisk/iokit/UfsBootstrap.cpp) 中提前返回，跳过内置 UFS 初始化和 GPT 扫描。音频 ADSP 与传感器 SLPI 的现有加载器会依次在 `modem_a`、`modem`、`modem_b` 中寻找各自的 MDT 文件。USB 模式下，这两条加载路径没有可用的本机分区表。

[dsp_inputs.py](dsp_inputs.py) 只核对已经提取到本地的单个目录。预检成功仍需另行实现受控的内存固件来源，才能让驱动使用这些文件。当前构建没有启用这个实验。

## 使用方法

从设备仓根目录运行，使用 Python 3.11 或更新版本及其标准库。将示例目录换成同一来源的本地提取目录。请勿提供分区设备、磁盘镜像、映射网络盘或含链接的目录。

```powershell
python -B porting/macos27/experiments/dsp_inputs.py D:\extracted\modem_a
python -B porting/macos27/experiments/dsp_inputs.py D:\extracted\modem_a\image --component adsp
python -B porting/macos27/experiments/dsp_inputs.py D:\extracted\modem_a\image --component slpi
```

默认检查两组文件。程序只在给定目录或它的 `image` 子目录中查看文件，按 ASCII 大小写不敏感的名称匹配，不从其他槽位补齐缺件。复用仓内的路径及只读文件检查。仅解析有大小限制的 MDT，分段文件只打开以检查类型、可读性与长度。

输出为 JSON。退出码 0 表示所选组件的文件布局符合检查条件，1 表示目录或文件检查失败，2 表示命令行参数有误。`required_bytes` 列出所需外部分段和最小字节数，`found_bytes` 给出实际长度，`errors` 列出问题。若 MDT 无法解析，无法推导后续文件清单。

## 检查规则

| 组件 | 元数据文件 | MDT 上限 | 预留区域起点 | 区域容量 |
|---|---|---:|---:|---:|
| ADSP | `image/adsp.mdt` | 32 KiB | `0x8BB00000` | 37 MiB |
| SLPI | `image/slpi.mdt` | 64 KiB | `0x88C00000` | 47 MiB |

- [QcomMdt.c](../../../package/soc/Qcom/scm/QcomMdt.c) 支持小端 ELF32、ELF64 以及 1 至 64 个程序头。工具检查表范围、地址加法、可装载段长度、最小和最大物理地址。固定地址镜像必须完整位于所属预留区域内。可重定位镜像的总跨度必须放得下。
- [QcomPas.cpp](../../../package/soc/Qcom/scm/QcomPas.cpp) 使用第一个哈希段，其长度必须非零。头部长度取程序头表末端与第 0 项文件长度中的较大值。头部加哈希最多 64 KiB。仅当哈希段文件偏移恰好等于头部长度时，才从 MDT 读取内联数据，否则需要对应的外部文件。预检按实际 MDT 长度拒绝截断的内联数据，避免固定容量缓冲区内的零填充掩盖缺失。
- [ADSP](../../../package/drivers/Audio/dsp/DaguAdspLoad.cpp) 和 [SLPI](../../../package/drivers/Sensors/qcom/slpi/DaguSlpiTransport.cpp) 对每个有文件内容的可装载段使用其程序头索引。编号是两位十进制，如索引 11 对应 `adsp.b11`。编号可跳过，纯零填充段无需文件。分段至少要有 `p_filesz` 个字节，允许尾部填充。64 KiB 是分块拷贝缓冲区容量，不限制分段总大小。

## 验证范围

```powershell
python -B porting/macos27/experiments/test_dsp_inputs.py -v
```

测试只生成临时合成数据。Windows 上将 `ZIG` 指向 Zig 0.15.2 或将其加入 PATH，并安装 MSVC x64 工具和 Windows SDK，可用实际的 `QcomMdt.c` 对照 8 组样例。无 Zig 时该项会显示跳过。其他宿主使用 `CC` 指定的 C 编译器或 `cc`。硬链接拒绝用例模拟文件链接数。

工具没有校验分段内容、签名、来源或固件版本，不解密、不运行固件、不向内核或设备提供文件。等长的错误分段仍可能通过。预检也没有验证实机内存保留、DSP 认证、音频播放或传感器数据。
