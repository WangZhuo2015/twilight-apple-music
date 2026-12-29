# Alpine ARM64 上的 amcore 媒体引擎

这份移植支持本地未加密 ALAC 播放。Slint 的 Apple Music 订阅点播仍使用原有播放器。这里没有可在 Alpine ARM64 上使用的订阅播放组件，也不读取浏览器或账号数据。

基于 [InkCitrus/apple-music-native-core 0.2.0](https://github.com/InkCitrus/apple-music-native-core/tree/f732912783bce13e49a4521af73cbe18356972ff)。上游 macOS ARM64 的音频输出依赖 Apple 平台。这里沿用 Linux 便携音频队列，给 ARM64 的 ALAC 解码器明确设置小端字节序，并限定使用 PulseAudio，避免在服务缺失时直接打开 ALSA。保留订阅授权检查。

## Linux ARM64 初始化

命令行和标准输入输出服务均识别 `linux-arm64`。服务的 `doctor` 返回以下字段。

| 字段 | 含义 |
| --- | --- |
| platform | 当前的操作系统与 CPU 架构 |
| helperStatus | 原生组件是否存在、具备执行权限且符合 ARM64 ELF 基本格式。此检查不会启动组件。 |
| runtimeManifestPresent | 构建中是否内置匹配当前平台的运行库清单 |
| sessionPresent | 原生服务能否读取已有的会话 |

平台与订阅播放能力分别检查。上游当前版本未提供 Linux ARM64 的播放组件和运行库清单。该目标不会自动选择 macOS ARM64 或 Linux x64 的清单。缺少组件时，命令行初始化返回 1，服务返回 `setup`，不会下载依赖或发起登录。此结果无法判断 Apple 库是否能在设备上加载。

## 构建与验证

在此目录运行。验证环境使用 Go 1.26、Zig、patch、tar 和 curl。Zig 以 Cortex-A35 为目标，动态链接 musl。构建器校验固定版本的源包，在临时目录应用补丁并复制许可证。可用 AMCORE_SOURCE_ARCHIVE 指向已有的同版本 GitHub 源包。

```sh
AMCORE_TESTS=1 ./build.sh ./arm64-out
```

将输出目录放在 Alpine ARM64 设备上，进入该目录运行。平台测试和解码测试均不打开声卡。

```sh
./amcore version
printf '%s\n' '{"id":1,"method":"hello"}' '{"id":2,"method":"doctor"}' '{"id":3,"method":"close"}' | ./amcore serve
(cd tests && ./runtimefiles.test -test.v)
(cd tests && ./codec.test -test.v && ./amcore.test -test.v -test.run 'TestReadALAC|TestInvalidALACEntry')
```

## 本地队列

使用普通用户和已配置低音量的 PulseAudio 会话。需要可访问的 libpulse.so.0。仅传入可信的本地文件，使用普通非分片 M4A 容器。该实验命令的播放器线性增益固定为 0.01。它不负责修改系统音量、配置扬声器或接管桌面。

```sh
./amcore local first.m4a second.m4a
```

标准输入每行可发送 `next` 或 `stop`。同格式自然衔接复用音频设备，手动切换先丢弃旧队列。输出每行一个 JSON 对象。`playing` 表示软件队列开始消费该曲目的音频帧。`waitUs` 计量从该次打开或切换开始到队列消费的时间，不能用来推断扬声器出声时间、曲间静音或在线订阅播放性能。

补丁涉及的上游代码许可见 [LICENSE.upstream](LICENSE.upstream)。构建产物的 licenses 目录保留 Go、Apple ALAC、miniaudio、mp4ff 和项目许可。
