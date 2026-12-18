# 从源码重建 Jarvis 录音端

[总览](../README.md) · [资料接入](connectors.md) · [权限及后台任务](operations.md)

公开版以 [AllDayRec](https://github.com/suyiiyii/alldayrec) 为基础。仓库保留 Jarvis 的定制文件。构建脚本拉取未经改动的上游文件，校验提交号，再覆盖本仓库的源码。录音服务与手机工程独立固定版本，不依赖原作者的服务器或手机签名。

| 层 | 上游版本 | 定制源码 |
| --- | --- | --- |
| 服务端与 Vue 界面 | [固定提交](https://github.com/suyiiyii/alldayrec/tree/2c5e3ad1b390f7ccf8f160a5905754a1102b10e1) | [Python](../src/recording/server/alldayrec) · [Web](../src/recording/web) |
| Flutter 与 iOS | [固定提交](https://github.com/suyiiyii/alldayrec/tree/ce46b005ab2be6b1c7a862c297a2b5ead0e4f450) | [Flutter](../src/recording/app/lib) · [iOS](../src/recording/app/ios) |
| 截图、提醒和实验性手表 | 可选本地目标 | [Apple 模块](../src/recording/apple) · [目标装配](../deploy/apple.rb) |

[上游 MIT 声明](../src/recording/LICENSE.upstream) 随修改文件提供。组装目录还有上游第三方声明。独立 SDK、模型及其授权由部署者自行准备。此仓库不代表上游项目。

![录音豆收音，iPhone 分段上传，Mac mini 保存并转写。回答回到手机。](../diagrams/system.svg)

## 1. 准备配置和源码

需要 Git、Python 3.11+、uv、Node.js、pnpm、FFmpeg。Apple 端另需 macOS、Flutter、Xcode 和对应平台 SDK。下列命令从仓库根目录执行。

```sh
umask 077
mkdir -p "$HOME/.config/jarvis-demo"
cp -n deploy/server.env.example "$HOME/.config/jarvis-demo/server.env"
```

先编辑刚复制的私有文件。模板使用本机 ASR 和回环地址。无需开通云服务也能先做编译验证。不要将配置或组装后的目录提交回公开仓库。

| 字段 | 用途 |
| --- | --- |
| JARVIS_ORIGIN | 读者自己的 HTTPS 入口，只填写协议、主机和可选端口。手机配对的地址须与它一致 |
| JARVIS_DEVICE | 录音来源名，必须与实际来源一致，同时供手机、网页和后端使用 |
| JARVIS_BUNDLE | 开发者自己的 bundle ID，供主应用、可选扩展和钥匙串组使用 |
| JARVIS_FIRST_BIND_MS | 首次绑定的 Unix 毫秒时间，决定设备历史回补的起点。未设置时覆盖接口拒绝推断。请先备份原录音 |
| LLM_BASE_URL / LLM_MODEL / LLM_API_KEY | 摘要服务使用的 OpenAI 兼容接口、模型和鉴权值。上游要求三项非空。默认示例指向本机 Ollama，若服务无鉴权且只监听本机可填本地占位值 |
| DATA_DIR / MODELS_DIR | 可选的私有存储和权重目录，运行账户须有读写权限。不要指到现有生产数据库做试验 |

```sh
set -a
. "$HOME/.config/jarvis-demo/server.env"
set +a
export BUILD="$HOME/jarvis-local-build"
python3 -B deploy/assemble.py "$BUILD"
(cd "$BUILD/web" && pnpm install --frozen-lockfile --ignore-scripts && pnpm build)
(cd "$BUILD/server" && uv sync --frozen --no-dev --extra local)
"$BUILD/server/.venv/bin/python" -B deploy/check_recording.py "$BUILD"
```

脚本只接受仓库外的新目录。配置中的入口、设备、bundle 会写入这份本机副本。修改这些值后请换一个空目录重新生成。Web 编译产物由服务端同源提供。自检会逐个检查静态资源路由、问答窗口、手表开关及默认的 AI 限制。

## 2. 运行服务

```sh
(cd "$BUILD/server" && .venv/bin/alldayrec --port 8770)
```

先确认本机摘要服务可用。首次启动需要下载 ASR、声纹等模型。主服务默认只监听回环，首次生成的配对凭证在私有数据目录的 tenants.json。沿用上游连接页面的配对流程，不要把凭证复制到代码、截图或共享日志里。手机访问需自建可信 HTTPS 入口，同时转发 WebSocket、API、页面和静态资源。不要直接开放无鉴权服务。

- [录音主路](../src/recording/server/alldayrec/device_pipeline.py) 接收分段、按实际时间对齐、转写并处理迟到的音频。实时页限制可见字幕，人物页按需加载其他声音。
- [问答支路](../src/recording/server/alldayrec/quick_ask.py) 支持选句和 Jarvis 唤醒词。默认取前后各两分钟，未来部分只取已到达的内容。启用前检查授权和模型配置。
- [声纹](../src/recording/server/alldayrec/voice_learning.py) 保留人工纠正。满足长度的新增样本累积到一批后才复核。可选 ReDimNet 模型的文件名、输入和校验值见 [voice_verify.py](../src/recording/server/alldayrec/voice_verify.py)。缺少增强模型时保留基础路径。阈值是策略目标，不代表实际场景准确率。
- [录音地点](../src/recording/server/alldayrec/recording_place.py) 关联采样时间与录音片段。手机按录音状态尝试半小时采样，区分实测、邻近估算和手动命名。地名查询可能向地图服务发送坐标，系统授权及后台条件会影响采样。
- [摘要](../src/recording/server/alldayrec/jarvis_focus.py) 在示例本机接口和模型匹配时尝试生成一分钟与五分钟概览。使用其他服务前检查录音内容是否允许离开设备。

## 3. iPhone 和截图分享

```sh
(cd "$BUILD/app" && flutter pub get && flutter test)
(cd "$BUILD/app" && flutter build ios --no-codesign --release)
```

需要可选组件时，在新组装的工程上安装 Ruby 的 xcodeproj gem，从本仓库执行下面的命令。可单独选择其中一项。脚本添加目标、启动回调、登录更新回调和嵌入阶段。修改后重新运行无签名构建。

```sh
ruby deploy/apple.rb "$BUILD" --share
(cd "$BUILD/app" && flutter build ios --no-codesign --release)
mkdir -p "$HOME/.local/share/alldayrec/jarvis-tools"
swiftc "$BUILD/apple/recognize.swift" -o "$HOME/.local/share/alldayrec/jarvis-tools/recognize"
```

- 分享扩展与主应用需要同一开发团队及正确的钥匙串访问组。截图经重新编码后发送到自己的服务，OCR 工具在 Mac 运行。截图和识别结果会存入私有目录。提醒同步需要系统提醒事项权限与可写列表。
- 日常配置只用录音豆和 iPhone。仓库保留旧版手表实验源码，默认不装。如需研究，在装配时另加 `--watch`。需要 watchOS SDK，并在服务端显式设置 `JARVIS_WATCH=1`。手表先交给已配对手机，手机收到和主机入库是两次确认。手势受设备、系统设置和前台状态限制。
- 无签名构建不能直接安装。在 Xcode 为每个目标选择自己的签名和能力。部分账号无法启用热点配置能力，可在本地 Signing.local.xcconfig 关闭 LR_ENTITLEMENTS，Wi-Fi 快传可能受限。
- 实机前先用测试设备检查首次绑定、录音开关、补传和原件保留设置。上游设备同步可能自动开录或清理已经确认接收的设备文件。未经同意不要采集他人的录音、声纹、图片或位置。
