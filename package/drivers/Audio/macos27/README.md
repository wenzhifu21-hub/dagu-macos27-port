# dagu 的实验性 macOS 27.3 音频 HAL

本目录只做离线构建和协议验证。默认 macOS 配置未请求音频探测，也未启用 HAL 挂载。脚本不会安装或加载插件，不会启动服务、写入设备或给功放上电。生成的插件包含真实的 IOKit 客户端，切勿放入系统插件目录。

## 在设备仓根目录验证

使用 Python 3.11 以上版本。Windows 需把环境变量 `ZIG` 指向 Zig 0.15.2 的 `zig.exe`。macOS 需安装带 macOS 和 iPhoneOS SDK 的完整 Xcode。

```sh
python package/drivers/Audio/macos27/build-hal.py --audit
python porting/macos27/test_audio_abi.py -v
python porting/macos27/test_audio_abi.py --candidate /path/to/kernel.macho -v
```

- `--audit` 输出 JSON，用 macOS arm64e C 和 iOS arm64e 内核模式 C++ 分别编译真实的 `DaguAudioAbi.h`。两者只生成临时目标文件。检查的时基为板级参数请求的 24 MHz，尚未实测硬件时钟。
- 提供 `--candidate` 时，只读核对 prelinked 内核中两个类的父类、槽数、五个虚函数覆盖及音频流入口。需要保留符号表的构建产物。这个检查无法证明 IOService 已注册或 CoreAudio 有权打开它。
- macOS 额外执行已有的输入属性测试和 `test-ring.c`。后者在内存中把插件的 WriteMix 和 ReadInput 回调与实际流处理函数相连，验证跨环、混音、限幅、声道顺序及缺帧补零。Windows 可另跑 `python porting/macos27/run_windows_drivers.py` 验证 ABI 和 DSP 纯逻辑。

## 仅在 Mac 上生成实验包

```sh
python package/drivers/Audio/macos27/build-hal.py --build
python package/drivers/Audio/macos27/build-hal.py --verify-only
```

工具只在 `build/dagu-audio/macos27/DaguAudio.driver` 生成本地副本，拒绝覆盖现有包。验证项包括 macOS 27.0 部署目标、arm64e MH_BUNDLE、工厂导出、Info.plist、4096 字节代码页的临时签名和文件清单。签名仅用于本地完整性检查。两条命令都复查共享头并输出 JSON。脚本没有改写指令，也不会修改系统信任设置。

## 硬件与剩余工作

| 项目 | dagu | pipa 参考 |
| --- | --- | --- |
| 服务类、魔数 | DaguAudio，0x55414744 | ShengAudio，0x53484155 |
| 输出、输入声道数 | 4、2（输入可缺省） | 2、1 |
| 接口版本 | v2 | v2 |

两种 v2 的缓冲区不可互换。沿用 dagu 的 48 kHz、S16LE、480 帧周期及 65536 帧环。控制区、输出环、输入环分别占 4 KiB、512 KiB、256 KiB。四路输出从 BL、BR、TL、TR 转为 BR、BL、TL、TR。没有引入其他机型的功放寄存器、设备校准或调音数据。

在考虑真实音频之前，仍须核对 26C5035r 上 CoreAudio 的加载兼容性、客户端访问授权、共享页长度和时钟一致性。macOS 插件沿用已有的系统时钟分支。内核端还需将 macOS 接口限定为启停输出及输入四个选择器，并验证与 dagu 固件匹配的 ADSP、CS35L41 保护与校准、WCD938x 采集路径。请勿套用 iPadOS 的探测参数。
