# 暮光 · Apple Music

面向触屏的第三方 Tauri 2 应用模块，负责资料库、队列、歌词、播放控制和 MusicKit 交互。页面通过宿主提供的 `call`、`on`、`go`、`edit` 和 `toast` 接口协作。入口为 [mount](twilight/web/music/index.js)，卸载时调用它返回的清理函数。WebView 不直接操作设备。

[Alpine ARM64 媒体引擎](native/alpine/README.md) 可单独构建，支持未加密的本地 ALAC 队列。[Rust 客户端](native/rust/README.md) 提供独立进程控制和原生播放条件检查。Apple Music 订阅播放仍走现有 MusicKit 会话。

另有独立的 [Slint 原生前端](slint/README.md)，支持 Mac 音乐 App 控制、XML 浏览、ARM64 离屏测试和 [X08C 实屏客户端](adapters/x08c/slint/README.md)。两种前端可以分别构建。Slint 可选配 [Rust 目录服务](data/README.md)，支持本机曲库快照和 Apple Music API 直连。

## DIY 音响用户

[组装 X08C 标准版](adapters/x08c/slint/README.md#标准版)后，在音响上登录自己的 Apple Music 账号即可。无需申请 Apple 开发者账号、配置应用密钥或运行项目专用服务器。订阅曲目需要有效订阅。缓存页由 Rust 本地读取，在线查询和订阅播放仍使用设备上的官方网页会话。

## 独立测试

在当前仓库用 Node.js 22 或更新版本运行。无需安装前端依赖、连接音响或登录账号。

```sh
node --test twilight/tests/*.test.mjs
```

## Mac 调试

按[宿主的快速开始](https://github.com/WangZhuo2015/x08c-alpine#mac)把本仓库和 x08c-alpine 放在同一目录。无需其他应用仓库。第一条命令启动应用，第二条运行回归。可在第一条命令末尾加上 `--library 文件路径` 指定本地输入。输入文件请保存在代码仓库外。

```sh
python3 -B ../x08c-alpine/workspace.py mac --apps music --page music
python3 -B ../x08c-alpine/workspace.py check --apps music
```

Mac 适配器读取从音乐 App 导出的资料库 XML。仅浏览和搜索曲名与艺人，忽略媒体地址，不读取音频、登录或播放。订阅、歌词、队列与连续播放的状态转换有独立的离线测试。

`twilight/tests` 下的组件用例由宿主的 `check` 命令在 WKWebView 中执行。合成数据只供测试使用。硬件适配器位于 `adapters/x08c`，仅在整合测试及板端组装时加入。设备文档里的相对路径以组装后的目录为准。

## 依赖与许可

[板端说明](adapters/x08c/apps/apple-readme.md)。在线播放使用官方网页、用户自己的授权和相应订阅，不分发浏览器、DRM 组件、歌曲、封面或歌词。图标另见 [Bootstrap 和 Lucide 声明](twilight/web/music/icons-license.txt)。

本项目与品牌方无隶属关系。原创代码采用 [MIT](LICENSE) 许可。第三方组件、商标和服务各自适用原有条款。
