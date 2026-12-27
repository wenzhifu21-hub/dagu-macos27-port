# dagu macOS 27.3 的临时 Data 卷

初次调试使用独立的 16 GiB APFS Data 种子。UEFI 将 `DBRDISK1` 装入 `PackedRAMDisk`。内核按构建时实测的 Data 卷 UUID 查找对应的 IOMedia，读写挂在 `/System/Volumes/Data`。三个经过签名校验的系统镜像始终只读。所有四个卷由内核挂载，无需添加自定义 fstab 条目。

## 容量和数据保留

默认启动不传 `data-persist` 和 `data-reset`。Data 的每次写入只影响内存，重启后丢失。逻辑容量 16 GiB，脏页和索引合计限制为 512 MiB。设定该限额是为了在 6 GiB 启动窗口中为内核和用户进程保留空间。它还未经实机内存压力测试。APFS 显示的可用容量可能远高于内存余量。

- 每次写入至多 4 MiB，由 IOKit 的同一把锁串行处理。即使已有页面被覆盖，写入也先暂存，全部复制成功后才替换旧页面。一次未对齐请求最多暂存 1,025 页和指针数组。
- 限额已满、分配失败或输入拷贝中断时，本次写入提交 0 字节。读取仍能看到上一次成功写入的内容。没有自动写入 UFS 的回退路径。
- 512 MiB 限额不包含原种子、启动器副本、一次请求的暂存空间或内核分配器开销。当前实现不回收已被文件系统删除的脏页。在 RAM 模式应关闭 swap，避免将交换文件再写回内存盘。此配置适合验证启动和基础操作，无法替代持久桌面。

## 生成与约束

上游 [UniXNU/RamBlock 847e7207](https://github.com/UniXNU/RamBlock/tree/847e7207056bd9d2b93543b43cc272fdf6ebf57d) 的 `NativeRamBlock.cpp` 对超过 2 GiB 的种子要求启用可写的持久存储。缺少该存储时，原路径拒绝写请求，macOS 无法按读写模式挂载 Data。

设备仓 `scripts/build-arm-driver.py` 仅在 macOS 的 RamBlock 构建里执行 `scripts/dagu/ramblock_cow.py`。脚本先核对源码、头文件及许可证的摘要，然后在 `build/ram-block/macos-cow/` 生成局部副本并加入 `DaguDataCow.h`。上游的 `SeedDisk`、`SHNGSEED2` 身份计算和显式持久化的直接 I/O 路径保持原样。每次 UFS 归档都会检查 `dagu_data_cow_limit_bytes` 标记。原始代码版权属于 UniXNU contributors，生成目录保留完整 BSD-2-Clause-Patent 许可。

设备专用版本拒绝未打包或非 16 GiB 的 Data 输入，也拒绝 `data-persist=1`，因为上游该模式的恢复代码依赖大盘未分配的 `sparse.pages`。请求持久模式时，如果驱动禁止写入或对应存储无法打开，内核拒绝提供该卷。默认配置无需任何持久写入授权。物理持久化未经真机验证。

## 宿主验证

从设备仓运行 `python package/drivers/UfsDisk/tests/test_data_cow.py`。默认依赖相邻的 `../UniXNU/drivers/RamBlock`，也可以通过 `--ramblock PATH` 指定已固定的同一源码。Windows 需要 Zig 和 MSVC SDK。macOS 与 Linux 使用 C++17、ASan 和 UBSan。

测试编译实际生成的种子导入、持久化选择、读写及释放代码，使用内存替身提供 IOKit 锁、描述符和 UFS 回调。覆盖首尾扇区、跨页、最大请求、内存耗尽、短拷贝回滚、关闭和重启。设备树解析、IORegistry 匹配、签名和实际 APFS 挂载需在其他阶段验证。
