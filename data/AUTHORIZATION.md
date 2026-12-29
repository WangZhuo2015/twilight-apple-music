# 在播放设备上授权 Apple Music API

默认模式可直接沿用播放器已有会话。要让 Rust 独立访问在线个人资料库，需要应用的开发者令牌，以及用户在同一设备对这个应用的授权。Apple Music 订阅本身不会签发开发者令牌。

此流程已通过本地签名、页面模拟及设备回环协议测试。真实 Apple 许可、网页弹窗和直连资料库仍需使用已启用 MusicKit 的应用验证。

## 开发机器

由 Apple Developer 团队的 Account Holder 或 Admin 按 [Apple 创建媒体标识和密钥的流程](https://developer.apple.com/help/account/capabilities/create-a-media-identifier-and-private-key/) 创建 Media ID，开启 MusicKit，关联 Media Services 密钥。描述会显示在用户的授权页面。签名使用对应的 Team ID、Key ID 和下载的私钥。项目不会代为注册标识、变更团队权限或创建密钥。

使用 Node.js 22 或更高版本。在以下命令中使用本机已有的变量，私钥和输出文件都应位于仓库外的私有目录。

```sh
node data/sign-developer.mjs "$TEAM_ID" "$KEY_ID" "$MEDIA_KEY_PATH" "$PRIVATE_DIR/player.musickit.json"
```

输入应为仅本人可读写的常规文件。工具使用系统密码库签发 ES256 JWT，有效期 30 天。输出只含开发者令牌，权限为 0600。文件已存在时拒绝覆盖。只把新生成的应用凭证通过可信通道送到目标设备。不要向设备发送签名私钥，也不要在日志、命令行或聊天中粘贴令牌。

## X08C

在 [Slint 前台目录](../adapters/x08c/slint/README.md) 同时部署本版本的 `music_grant.py`、`catalog_pipe.py`、`launch.py`、`slint_service.py` 和 `slint-kiosk`。按原前台运行权限启动，设备端配置文件应由启动用户持有，目录权限 0700，文件权限 0600。请为新授权使用新文件，验证成功后再替换旧配置。

```sh
python3 -IB launch.py ./twilight-music --authorize-api "$DEVICE_CONFIG"
python3 -IB launch.py ./twilight-music --api-credentials "$DEVICE_CONFIG"
```

第一条在音响本机打开授权页。点「授权此设备」，只在 Apple 界面中确认。看到验证成功后返回桌面。第二条用同一设备的配置启动直连模式，检查资料库上方是否显示「直连」。不要把已授权的文件复制到其他设备。更换账户、撤销授权或凭证过期时，请重新签发并授权。移除配置后可继续使用默认模式。

授权页仅监听本机回环地址的 43921 端口。每次启动为当前会话生成随机值，限制请求来源、大小和重复回调。页面调用 [MusicKit JS](https://developer.apple.com/musickit/) 发起授权。服务向 [用户地区接口](https://developer.apple.com/documentation/applemusicapi/get-a-user%27s-storefront) 验证授权，取得地区后才以原子替换方式保存。用户取消、请求失败和授权失效都保留原配置。应用不需要读取浏览器配置文件、Cookie 或密码。

[Apple 说明了用户令牌的设备范围](https://developer.apple.com/videos/play/wwdc2022/10148/)。直连适用于元数据。播放使用设备上的原有播放器，仍需相同账号和有效订阅。

## 离线检查

```sh
node --test data/sign-developer.test.mjs adapters/x08c/slint/grant.test.mjs
python3 -IB adapters/x08c/slint/test_grant.py
```

这些检查使用临时密钥、模拟的 MusicKit 和本机 HTTP 回环。不会联系 Apple，也不会读取现有账户。
