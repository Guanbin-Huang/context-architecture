# 整套 Jarvis，按设备找源码

[首页](../README.md) · [八个使用场景](cases.md) · [部署与权限](operations.md)

![随身录音、微信和外部资料分别接入。Mac mini 保存原文。用户按需查证，主动提醒另查获准的线索。](../diagrams/overview.svg)

图中的“资料库”是对多份本地档案的统称。录音服务有自己的数据库。跨来源查找要先导入，主动提醒有单独的授权范围。把一份资料放进搜索库，不会自动允许后台模型读取它。

## 安装顺序

1. **先试检索**。跑首页的离线演示。接着用[导入教程](connectors.md)导入虚构记录，检查能否搜到、能否打开原文。
2. **再接手机**。看[录音端重建指南](recording.md)，先跑本地服务，再设置自己的 HTTPS 地址和 Apple 签名。
3. **按需要加来源**。微信可选文件导入或兼容读端。会议和作品也可以从已有档案导入。先查一小段，核对发送者和日期。
4. **最后开提醒**。先关闭发送看判断结果。出行通道单独启用，和普通提醒分别暂停。

## 设备与代码对照

| 在哪儿 | 负责什么 | 源码 |
| --- | --- | --- |
| iPhone | 连录音豆、看电量、传音频、采位置 | [蓝牙连接](../src/recording/app/ios/Runner/BeanLink.swift) · [录音与位置](../src/recording/app/ios/Runner/Recorder.swift) · [首页](../src/recording/app/lib/home.dart) |
| 手机分享菜单 | 选一张图，发给自己的 Mac 识别 | [分享扩展](../src/recording/apple/share) · [文字识别](../src/recording/apple/recognize.swift) |
| Mac mini | 收音频、整理迟到片段、生成逐字稿、关联地点 | [录音处理](../src/recording/server/alldayrec/device_pipeline.py) · [补传](../src/recording/server/alldayrec/late_backfill.py) · [地点](../src/recording/server/alldayrec/recording_place.py) |
| Mac mini 和网页 | 回听、改说话人、声纹复测 | [人物页](../src/recording/web/src/pages/Speakers.vue) · [声纹学习](../src/recording/server/alldayrec/voice_learning.py) |
| 手机和 Mac mini | 唤醒、问答、提醒事项、操作确认 | [问答](../src/recording/server/alldayrec/quick_ask.py) · [提醒](../src/recording/server/alldayrec/jarvis_reminders.py) · [操作](../src/recording/server/alldayrec/jarvis_actions.py) |
| MacBook Air | 微信只读查询、账号核对、分批传输 | [手机查询桥接](../src/recording/bridge/read.py) · [导入](../src/ingest.py) · [全量与增量](../src/sync.py) |
| 归档机 | 飞书逐字稿、Codex 会话、本人作品和评论 | [来源转换](../src/sources.py) · [作品导入](../src/creator.py) |
| 归档机 | 找关键词、相近说法、原消息 | [全文库](../src/library.py) · [本地向量](../src/vector.mjs) · [命令行](../contextctl.py) |
| Mac mini | 判断责任人、是否提醒、如何处理反馈 | [依据](../src/ownership.py) · [判断](../src/proactive.py) · [通知](../src/notify.py) · [复盘](../src/reflect.py) |
| MacBook Air | 识别车票、安排出门和面试提醒、处理改签 | [规则](../src/travel.py) · [来源](../src/travel_sources.py) · [发送](../src/travel_delivery.py) · [可选同步](../src/travel_mirror.py) |
| 自有服务器，可选 | 检查专用反向 SSH 隧道 | [守护程序](../deploy/alldayrec-tunnel-guard.py) · [服务模板](../deploy/alldayrec-tunnel-guard.service) · [定时模板](../deploy/alldayrec-tunnel-guard.timer) |

## 下载后还缺哪些东西？

- **基础工程**由[组装脚本](../deploy/assemble.py)拉取固定版本的 AllDayRec，再覆盖本仓库中的定制文件。手机版本为 1.6.38+96。当前日常组合是安克录音豆和 iPhone。旧手表模块只保留作实验参考。
- **外部依赖**包括自备的硬件、模型、Apple 签名、HTTPS 服务、授权读端和飞书账号。微信私有 live 扩展、平台登录态、个人账号专用的采集脚本和定时任务未打包。自有作品用已导出的档案接入。仓库不附第三方客户端、模型权重或可直接安装的签名包。
- **私人数据**包括录音、声纹、坐标、聊天、截图、行程、学员资料、个人复盘、服务器地址、凭据和历史运行日志。它们留在自己的设备。示例和测试使用虚构材料。
- **部署记录**里的旧工程、临时试验、调试截图、编译缓存和备份不参与重建。对照[配置示例](../config.example.json)和[服务变量](../deploy/server.env.example)新建自己的私有配置。

可选隧道模板仅适用于独占的 Linux 反向转发，示例端口为回环地址 18770。运行 `python3 -B deploy/alldayrec-tunnel-guard.py --check` 只测合成样本。服务模板的 `--recover` 会终止判断为卡死的专用 SSH 会话，启用前需确认端口、进程和自动重连机制，不要套在共享隧道上。
