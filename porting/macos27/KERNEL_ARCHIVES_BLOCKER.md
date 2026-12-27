> 历史记录，保留当时的错误和判断。当前配置与验证结果请看 [移植进度](README.md)。

# dagu macOS 27.3 — macOS kernel.archives 阻塞清单

状态：**未解决**。目前 `[os_overrides."macos-27.3-26C5035r"]` 没有 `kernel.archives` / `components.include` / `kernel.embedded_components`，所以会继承 iPadOS 17 的值。我们打开了 `CONFIG_XNU_BUILD_ARCHIVES=y`（官方 macOS 27.3 文档要求），`unixnu/kernel.py:build_archives()` 就会真的执行那些 iPadOS 17 配方，所以这不是“无害继承”。

## 当前仍被继承的配方

```
build-corecrypto-14.py
build-corecrypto-14.py --namespace
component:ArmDTPlatform
component:ArmCpu
component:SoftwareAES
build-software-aes-bindings.py
build-arm-driver.py NativeVirtioBlock --verified-root --verified-root-bundle
component:RamBlock
component:VirtioMmioBlock
build-verified-root-probe.py --component os --include-systemos
build-libpthread-kernel.py
component:AppleKeyStoreState
dagu/dagu-gop-display.py --with-presenter
dagu/dagu-make.py all
```

其中 `dagu-gop-display.py` 明确写死 iPadOS 17.7.11 / 21H461（文件顶部说明、`verify()` 的 IOMobileGraphicsFamily/IOHIDDevice/ALS 锚点、生成的 IOHIDDevice.h 等）；同一脚本还在 `[kernel.embedded_components]` 同时为 `GopFramebuffer` 和 `VerifiedRoot` 的构建链服务。换到 26C5035r 必须先拿到它的 kernelcache/IPSW 重新审计这些 vtable/符号；不能靠改个常量。

在 `scripts/dagu/` 下命中 `21H461` 或 `17.7.11` 的文件（grep 计数，2026-12-26）：

| 文件 | 命中数 |
|---|---|
| userland/dagu-bt-userland.py | 20 |
| dagu-gop-display.py | 19 |
| userland/dagu-wifi-userland.py | 10 |
| userland/dagu-lockdown-pairtrust.py | 5 |
| tests/test_single_apfs_builder.py | 4 |
| userland/dagu-diag-userland.py | 4 |
| build-single-apfs-image.py | 3 |
| build-dagu-owner-trust.py | 2 |
| compose-hooks.py | 1 |

## 未选的做法

- 没有把 `kernel.archives` 写成空数组或删掉 `CONFIG_XNU_BUILD_ARCHIVES`：那只是让错误晚一点出现，仍不能编译出一个能 boot 的 kernel。
- 没有把 pipa/sheng 的 archives 原样拷贝：它们带各自 GPU/UFS/display/audio 驱动与地址。

## 解锁需要

1. macOS 27.3 26C5035r 的 kernelcache（decompressed）与 dyld shared cache / IPSW（或至少用于审计的 kernelcache + headers）；
2. 在 Mac 上做一次 `unixnu build kernel --os macos-27` 的编译循环；
3. 逐个把上面配方改为 macOS 版本，并验证 `unixnu kernel preflight` 的 archive path 全部存在。

代码入口：`../UniXNU/scripts/unixnu/kernel.py:180`（`build_archives`）与 `:219`（`preflight`）。
