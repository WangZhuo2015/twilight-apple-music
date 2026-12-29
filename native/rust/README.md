# twilight-amcore

供 Rust 应用使用的 [amcore 协议 1](https://github.com/InkCitrus/apple-music-native-core/blob/f732912783bce13e49a4521af73cbe18356972ff/docs/PROTOCOL.md) 客户端。库只依赖 serde_json 和标准库。通过标准输入输出管理独立的 amcore 子进程，不链接 Go，也不会自动调用网页播放器。运行时仍需要 amcore 和目标平台可用的播放组件。当前 Slint 默认播放路径未变。

## Alpine ARM64

在本目录执行以下命令。已有 musl 标准库时可将 MUSL_SYSROOT 指向含 lib/rustlib 的目录。

```sh
cargo test --locked
rustup target add aarch64-unknown-linux-musl
./build-arm64.sh
```

将 target/aarch64-unknown-linux-musl/release/twilight-amcore 和[媒体引擎](../alpine/README.md)放到目标设备同一目录。在普通用户会话中运行以下命令，参数必须指向可信的可执行文件。

```sh
./twilight-amcore ./amcore
```

命令行只做诊断。它启动新的服务，检查协议，把该子进程音量设为 1%，回读确认后检查格式、助手和会话，最后关闭进程。不会改系统音量、调用登录、列出账户或播放曲目。返回 0 仅表示前置条件存在。返回 2 时查看 blocked 字段。

| 结果 | 含义 |
| --- | --- |
| MissingHelper | 当前包缺少原生播放组件。账号尚未参与播放验证。 |
| NeedsSignIn | 未发现该组件可用的原生会话。 |
| UnsafeVolume | 无法确认播放器进程增益在 0% 到 1% 之间。 |
| Unsupported | 版本或操作不受支持。 |

## 嵌入

在播放工作线程中创建 Client，调用 capabilities 和 state 读取运行状态。play 接受当前曲目和可选的下一曲 ID，向已有授权的服务发送控制请求。预备下一曲的实际行为由服务决定。pause、resume、stop 和 close 分别控制暂停、继续、停止和退出。不要向客户端传递密码、网页会话或签名材料。

要测状态延迟，在调用 play 前启动单调计时，创建 PlaybackTiming 并把经过时间和每次查询得到的 State 传给 observe。仅在当前曲目匹配、时长有效、音量大于零、状态持续为 Playing 且进度前进至少一秒时，才返回首次播放状态和进度确认时间。此指标不能证明扬声器已经出声。真实设备还需独立确认系统音量和音频路由。

## 当前验证范围

X08C 的 Alpine ARM64 实测可启动服务、读取状态、设置进程音量并退出。该构建上报 ALAC 可用、AAC 不可用，助手和原生会话均缺失。音频控制命令尚未通过订阅曲目验证。

[上游构建脚本](https://github.com/InkCitrus/apple-music-native-core/blob/f732912783bce13e49a4521af73cbe18356972ff/scripts/build.py#L20-L22)没有 Linux ARM64 目标。macOS ARM64 依赖 Apple 平台环境，Linux x64 版依赖 x86-64 与 glibc。这里的 Rust 客户端只管理应用和服务的通信，不能替代平台授权组件。
