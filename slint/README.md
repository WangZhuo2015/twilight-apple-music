# 暮光音乐 · Slint

独立 Rust 前端，和 [Web 版](../README.md) 并存。窗口默认为 1280 × 800。桌面通过 macOS 的音乐 App 读取曲目和发出控制指令。Linux 测试直接使用 Slint 的软件渲染器。两个入口共用同一个界面和状态处理，不依赖板级服务。

## Mac 运行

在本目录使用 Rust 稳定版，构建时会嵌入图标。第一次启动时没有预置曲目。

```sh
cargo run --locked --release
```

- 点击「连接 Mac 音乐」时才会使用系统自动化。若系统提示，请确认是否允许控制音乐 App。连接后每两秒同步状态。选曲、暂停、切歌、随机、循环、定位和音量交由音乐 App 执行。当前视图按资料库顺序显示歌曲，未读取系统待播队列。此入口不实现独立的 MusicKit 登录和音频解码。
- 可通过「导入资料库」或 `--library Library.xml` 只读浏览音乐 App 导出的 XML。只保留曲名、艺人、专辑和时长，忽略媒体地址。XML 不提供播放权限。
- 可选 `--lyrics-dir DIR` 从指定目录读取 `艺人 - 曲名.lrc`，可选 `--art-dir DIR` 读取 `艺人 - 专辑.jpg`、`.jpeg` 或 `.png` 作为当前大封面。缩略图和缺图时的封面使用内置程序绘制的插画。请将个人文件放在仓库外。
- 点击底栏或上拉封面展开，点歌词定位，点右上方按钮切换歌词与列表，下滑封面或按 Esc 收起。无声预览使用合成元数据和本地计时器，第一首包含原创测试文字。切换预览不会控制系统音乐。

```sh
cargo run --locked --release -- --review --focus
cargo test --locked
cargo run --locked --release -- --bench --rotate
cargo run --locked --release -- --snapshots out
```

`--snapshots` 写入新文件。重复运行时使用空目录。可通过 `--smoke` 在窗口打开后自动退出。

## ARM64 离屏测量

使用带自包含 musl 标准库的 Rust 工具链。脚本只构建，不连接或安装到设备。

```sh
rustup target add aarch64-unknown-linux-musl
./build-arm64.sh
```

在有文泉驿正黑字体的 AArch64 Linux 环境中，使用构建得到的 `target/aarch64-unknown-linux-musl/release/twilight-music` 运行 `--bench --rotate` 或 `--snapshots 新目录`。此构建仅支持离屏验证，未接管显示器、实体触控或音频。软件路径保留封面位置和大小过渡，直接绘制不透明背景以减少混合。

测量程序预载 48 行、8 种缩略图。每轮以每秒 60 次指针移动的节奏拖动 444 像素，持续 1.2 秒，共四轮。按区域像素抽样统计实际变化的输出，最后一个事件在 1.2 秒边界触发，通常最多计入 71 帧。旋转模式使用 800 × 1280 的复用 RGB 缓冲区。渲染耗时包括更新动画和绘制。展开采样包含左侧区域其他变化，不能解读为封面独立帧率。该结果不包含 LCD 刷新、网络或真实媒体播放。Web 与 Slint 的数据加载、缓存和合成路径有差异。

## 许可

原创代码沿用 [MIT](../LICENSE)。[图标许可](../twilight/web/music/icons-license.txt) 随原项目保留。Slint 1.19.1 依赖适用其[上游许可](https://github.com/slint-ui/slint/tree/v1.19.1/LICENSES)，分发链接后的应用时另行遵守所选条款，特别注意嵌入式设备的适用范围。
