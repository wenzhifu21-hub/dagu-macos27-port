# macOS 27.3 移植下一步（M1 → M2）

当前阶段：只是差异审计。以下按顺序做；箭头前必须确认前一步完成。

1. [ ] 把 pipa 的 macOS 27.3 profile 处理为 dagu 可选 profile 草稿：macos-27.3-26C5035r -> configs/dagu_macos_defconfig（先放 `porting/macos27/drafts/`，不接 build）。
2. [ ] 逐项映射 8 个值不同的共享配置（见 CONFIG_DELTA.md），先别碰 `CONFIG_XNU_DAGU_SINGLE_APFS` / owner chain 旧路径。
3. [ ] 对照 pipa 的 `patches/xnu-12377` 与 dagu 的 `patches/xnu` 结构，建立共同的 xnu-12377 arm64e patch 队列；(blocker: 需要 pipa 的 XNU 12377 源码和 IPSW，当前机器没有)。
4. [ ] 用 dagu 的 UEFI / DarwinBoot 构建链验证单模块 host tests / `check-device.sh`。
5. [ ] 第一次只做 `fastboot boot` 临时启动测试，不 `flash boot_b`；失败就回 Android。

## 硬阻塞

- macOS 27.3 IPSW 26C5035r 约数 GB，尚未下载；需要 macOS/Xcode 或相应 Linux 工具链。
- UniXNU 官方框架 + pipa 的 xnu-12377 patches 还没拉进本地依赖目录。
- 目前没有修改 dagu 的 board.toml 或 defconfig；必须在完成配置映射后才建立第一个可构建 commit。
