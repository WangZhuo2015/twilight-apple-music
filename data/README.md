# twilight-data

独立的 Rust 目录服务。进程仅通过标准输入输出与宿主交换单行 JSON，无监听端口、图形依赖或板级驱动。当前接入 [Slint 音响前台](../adapters/x08c/slint/README.md)。Tauri 和 Mac 音乐 App 适配器可以照常独立使用。

## 数据来源

| 条件 | 目录、搜索与图片 | 点歌 |
| --- | --- | --- |
| 无单独 API 配置，命中本机快照 | Rust 直接读 SQLite，无需启动浏览器 | 从当前官方会话重新核对顺序和身份 |
| 无单独 API 配置，缺页或主动刷新 | 由宿主调用已登录的 MusicKit，Rust 整理、分页、缓存 | 使用刚核对的临时句柄 |
| 配置开发者令牌和当前用户授权 | Rust 经 HTTPS 调用 Apple Music API，直接获取列表和小封面 | 仍由当前 MusicKit 会话核对并播放 |
| 仅配置开发者令牌 | 公共搜索和榜单可直连，个人资料库交给官方会话 | 同上 |

直连覆盖歌曲、专辑、艺人、歌单、最近添加、播放历史、榜单、分类型搜索及子页。仅允许固定 API 主机和资源路径。下一页只读取数字偏移。封面通过单独的无授权请求获取，限制来源、解码尺寸和响应大小。直连收到授权错误时会向上报告。登录、订阅播放、播放队列实况、正在播放的大图和歌词仍在原播放器内。服务不接收浏览器 cookie，也不会获取音频文件。

## 构建及离线测试

在仓库根目录执行。需要支持 2024 edition 的 Rust，集成测试另需 Python 3。测试使用合成数据，无需账户或网络服务。

```sh
cargo test --manifest-path data/Cargo.toml --release --locked
cargo build --manifest-path data/Cargo.toml --release --locked
SLINT_TEST_DATA="$PWD/data/target/release/twilight-data" python3 -IB adapters/x08c/slint/test_catalog.py
```

ARM64 Linux 静态构建另需 Zig、Bash 和对应的 Rust 标准库。输出为 `data/target/aarch64-unknown-linux-musl/release/twilight-data`。自定义 Cargo 输出目录时按实际目录取文件。

```sh
rustup target add aarch64-unknown-linux-musl
./data/build-arm64.sh
```

## 授权与缓存

如需签发应用令牌并在音响本机授权，见 [MusicKit 授权步骤](AUTHORIZATION.md)。

可选的 `--api-credentials` 接受存放于仓库外、由启动用户持有、权限 0600 的常规 JSON 文件路径。字段为两位小写地区代码 `storefront`、应用的 `developerToken` 和可选的 `musicUserToken`。请通过应用自己的 [Apple Music 授权流程](https://developer.apple.com/documentation/applemusicapi/user-authentication-for-musickit) 提供与播放器相同地区和账户的有效授权。不要把签名私钥下发到音响。切换授权文件需重启程序。直连仅使用进程内数据库。

默认使用设备运行时目录中的私有 SQLite 数据库。仅保留已登录会话的列表展示字段、单向身份摘要、数字游标和缩略图。搜索词和搜索结果页不写入快照。库列表和图片最多 12 小时，历史 15 秒，其他页面 10 分钟。最多保留 96 页和 256 张小图。若退出时缩略图还没下载完，缓存页用占位图并保持浏览器关闭。可手动刷新获取缺失封面或更新资料库。缓存中有私人曲库名称，禁止提交或分享。

每次正常退出后才允许下次复用。启动时按浏览器配置目录和偏好文件的元数据检查连续性，不读取文件内容。这项检查无法证明远端账号仍然有效。多人共用设备时，请在应用内切换账号以清空缓存。若出现异常退出、配置变化或明确的授权拒绝，则重新加载。重新点歌会逐项比对地区、资源摘要、类型、时长及可播状态，变化时要求刷新。播放句柄仅供当前播放器使用。

## 进程接口

先发送包含 `scope` 和可选 `config` 的初始化消息。后续操作有 `list`、`thumbs`、`prime`、`select`、`keep`、`clear` 和 `close`。UI 看到的引用仅在页面存续期间有效。宿主按 [catalog_pipe.py](../adapters/x08c/slint/catalog_pipe.py) 处理读取请求，在网络等待期间释放管道，随后带上对应请求与响应重试。切换账户时废弃所有待处理的旧结果。返回的播放命令仍需由宿主检查页面版本并交给播放器执行。
