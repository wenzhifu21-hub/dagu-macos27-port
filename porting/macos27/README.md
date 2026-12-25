# dagu（小米平板 5 Pro 12.4）macOS 27.3 移植工作区

**状态：M1 配置差异审计，尚未编译、尚未生成可启动镜像。**

基线：`hysonli1/UniXNU-dagu` @ `e72f60627ea8`（iPadOS 17.7.11），原仓库在 `../../refs/UniXNU-dagu/UniXNU-dagu-main`。
本轮只把基线复制到 `../../work/UniXNU-dagu-macos27` 并加了 `porting/macos27/` 文档；未改 `board.toml`，未改 `configs/dagu_defconfig`。

## 已确认设备状态（2026-12-25）

- 22081281AC / dagu / 12GB + 512GB；Android 14 / HyperOS `OS2.0.10.0.ULZCNXM`。
- bootloader 已解锁；`current-slot: b`；`slot-unbootable:a:yes`（A 槽已被标记不可启动）。
- `userdata` 约 464.15 GiB；boot 分区各 192 MiB；max-download-size 768 MiB。
- 已在 TWRP 3.7.1 中 root 备份 boot 链、dtbo、vbmeta、misc、persist、GPT 头；文件在 `../../backups-20261225/`（SHA256SUMS.txt）。备份后已回 Android。
- TWRP 镜像：`kasuha07/device_xiaomi_dagu-TWRP` release dagu-miui14-a13-r3；只 `fastboot boot`，未 flash。

## 文件

- [CONFIG_DELTA.md](CONFIG_DELTA.md)：pipa macOS 27.3 defconfig 与当前 dagu defconfig 的定量差异。
- [config_delta.json](config_delta.json)：同内容的机器可读版本。
- [NEXT_STEPS.md](NEXT_STEPS.md)：接下来的任务顺序和硬阻塞。

## 铁律

- 不修改官方 UniXNU 框架。
- 不改 Android 的 `userdata`；不随意写分区。新镜像优先 `fastboot boot` 临时测试。
- macOS 27.3 的 arm64e SW-PAC / xnu-12377 工作不是配置开关；必须先从 pipa 参考仓移植并单独验证。