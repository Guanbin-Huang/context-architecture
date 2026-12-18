# 车票、航班和面试怎么提醒

[首页](../README.md) · [出行代码](../src/travel.py) · [合成票面与测试](../tests/test_travel.py)

假设我早上 9 点半才确认了一张 11:53 的票。按规则，09:20 的准备提醒已经过期，跳过。09:50 提醒我动身，留 70 分钟路程，目标 11:00 前到站，再留 53 分钟进站。假如我回复“已出发”，就不再按旧安排催我。

| 已核实的事情 | 什么时候提醒 |
| --- | --- |
| 高铁 | 默认提前 123 分钟动身，动身前半小时准备 |
| 航班 | 默认提前 210 分钟动身，动身前半小时准备 |
| 已接受的面试、重要预约 | 提前 45 分钟检查准备情况，提前 10 分钟核对入口 |

时间按北京时间计算。这里没有实时路况，不会查订票系统。票面不完整、图片未下载、会话没选、机器休眠或服务离线都可能漏提醒。以实际票面、现场通知和日历为准。

## 先用假数据跑一遍

在仓库根目录运行，无需私人配置。测试会模拟改签、重复票、他人的票、发送超时、暂停和恢复。

```sh
CONTEXT_HOME="$(mktemp -d)" python3 -B -m unittest discover -s tests -p test_travel.py
```

## 接自己的设备

在 Air 上准备 `~/.local/bin/lark-cli`、有权限的个人飞书账号和应用。需要票图时另备 `~/.local/bin/wechat-cli` 的兼容 live 扩展，以及能编译 Apple Vision 的 Swift。仅用日历时，保留空的 channels，跳过 Swift 编译。

```sh
umask 077
export CONTEXT_HOME="${CONTEXT_HOME:-$HOME/.local/share/jarvis-context}"
mkdir -p "$CONTEXT_HOME/travel/state"
cp -n examples/travel.json "$CONTEXT_HOME/travel/state/config.json"
swiftc src/travel_vision.swift -o "$CONTEXT_HOME/travel/travel_vision"
```

只改仓库外的副本。新账号使用新目录。不要把这些值或截图贴到公开问题里。

- `air_fp` 绑定当前飞书账号和应用。先在本机核对身份，再运行 `PYTHONPATH=src python3 -B -c 'from travel_delivery import identity; print(identity()[1])'`，把校验值填入。配置文件权限应为 600。
- `calendar` 默认为 false。改为 true 才读取未来 48 小时附近的日历，筛选已接受且未取消的面试和重要预约。
- `channels` 是自定短名到准确会话 ID 的映射。只放获准读取的会话。`wx_source` 填 live 状态中的 `meta.source_id`，`wx_self` 填本人微信发送者 ID 的 UTF-8 SHA-256 十六进制摘要。只识别本人发出的、附近有出行文字的本地图片。临时图片识别后清理。
- `passenger_hashes` 可留空。若填写，使用本人票面姓名的同种摘要，摘要也应保密。无法确定归属时先发确认问题，引用回复“是我的”才排期。引用回复“已取消”“已改签”“不是我的”可停止相应旧提醒。
- `mirror` 默认空。指定已核实的 SSH 别名后，Air 会向 Mini 的 `~/context-architecture` 发送行程摘要，包括车次、时间、起终点、提醒状态及反馈，供去重和统计。Mini 不代发。远端暂停后只查询暂停状态。

## 预览和发送分开

```sh
python3 -B src/travel_sources.py --scan
python3 -B src/travel_delivery.py --dry-run
```

第一条会读取已启用的来源，更新本地记录，有镜像配置时会同步。第二条只显示状态与排期。只想试看时保留 `armed: false`，并让 `mirror` 为空。

确认接收者是自己，且允许发出真实通知后，才把 `armed` 设成 JSON 布尔值 true 并运行 `python3 -B src/travel_delivery.py --send`。会再核对身份、来源和反馈。发送结果不明时避免自动重发。两个命令都是单次执行。日常部署可按 120 秒扫描、20 秒检查到期项的间隔自行调度。仓库不自动安装出行任务。

临时暂停可在 `$CONTEXT_HOME/travel/state` 放一个名为 `PAUSE` 的空文件。飞书应用单聊也可回复“暂停出行提醒”或“恢复出行提醒”。已交给飞书的消息不能由暂停操作撤回。
