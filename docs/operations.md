# 双机部署、权限和日常运行

[总览](../README.md) · [资料接入](connectors.md) · [手机和录音服务](recording.md)

## 两台机器怎么分工

先在两端分别克隆同一版本，在各自仓库运行 `python3 -B contextctl.py init`。只编辑仓库外的私有配置。两端填写相同的 wechat.account，并将归档端生成的 archive.store_id 填入采集端。这个随机标识用于防止把旧队列送到错误的库，连接身份仍由 SSH 核验。

| 字段 | 采集端 | 归档端 |
| --- | --- | --- |
| archive.remote | 自己已验证的 SSH 主机别名 | 留空 |
| archive.fallback | 可留空，或指向同一归档端的另一条已验证路由 | 留空 |
| archive.remote_command | 归档端可执行包装脚本的绝对路径 | 本机不需要 |
| archive.embedding_model | 留空 | 指向自己的本地模型 |
| wechat.live_directory | 全量采集使用，见接入说明 | 留空 |
| assistant | 默认关闭 | 按需要选择启用 |

先独立核对 SSH 主机指纹、登录用户和目标目录。程序使用批处理模式和严格的主机校验，不自动接受陌生主机。给采集端的 SSH 账号限制好权限。归档端的包装脚本示例如下，把实际路径写入你自己的脚本，赋予运行用户执行权限。不要把私人脚本推送回来。

```sh
#!/bin/sh
set -eu
umask 077
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
export CONTEXT_HOME="$HOME/.local/share/jarvis-context"
exec python3 -B "$HOME/context-architecture/contextctl.py" "$@"
```

先用虚构样本测试双机，再读真实资料。采集端运行 ingest 和 status，归档端核实 status、search 和 open。离线期间，采集端保存压缩待送批次。网络恢复后运行 `python3 -B contextctl.py drain` 或等下一轮调度。换账号、切换归档目标请另建私有数据目录，不要改旧库的绑定字段。

## 手机里的任务怎样交给电脑

录音服务使用 [server.env.example](../deploy/server.env.example) 的本地副本。任务类型默认留空，只有启用的操作能进入确认流程。

| 配置项 | 授权范围 |
| --- | --- |
| JARVIS_ALLOW_AI=1，JARVIS_MODEL | 允许问答和指定文稿功能调用已经登录的 Codex CLI。需要可用模型名。录音邻近片段可能会传给模型 |
| JARVIS_ALLOW_WEB=1 | 独立允许问答中的公开主题检索，默认关闭 |
| JARVIS_ACTIONS | 逗号分隔，可选 wechat_read、feishu、calendar、computer |
| JARVIS_COLLECTOR | 仅在启用微信只读查询时填写已核实的采集端 SSH 别名 |

语音产生任务草稿。用户核对预览后提交一次性确认。微信只支持指定联系人、指定日期的读取，不提供发送命令。将 [采集端桥接程序](../src/recording/bridge/read.py) 安装在采集账户的 `~/.local/share/jarvis-air/read.py`，可执行的 wechat-use 放在该账户的 `~/.local/bin`。它要求 live contacts 和 live history，重名时停止。该通道只返回最近 30 条的有限文字，与历史归档分开。

飞书操作需要在归档主机授权 lark-cli。确认后可按预览给单个联系人发消息或创建个人日程。computer 仅支持状态、笔记、目录和生成文稿。请逐项启用，不要给无关账户或外部服务提供操作权限。

## 主动提醒怎样控制

这是独立的后台进程，使用私有 config.json 中的 assistant 段。它没有自动读取微信检索库的代码。它和手机问答的模型授权分别控制。

1. 绑定 device 和 transcript_db，指向所选来源和自己的 AllDayRec live.db。有意使用的主题词可放在 topics。
2. 确认本机 Codex CLI 已登录并支持代码所用的受限参数，填写 model，按需开启 enabled 与 allow_model。模型可接收经过筛选的短文本。正则过滤不能替代人工授权。
3. 要读取日历，先确认 lark-cli 当前用户就是提醒接收人。将其 openId 原始字符串的 SHA-256 十六进制摘要填入 recipient_digest，再开启 calendar。摘要也属于私有配置。要实际给自己发送提醒，另需 notify_self 和飞书机器人权限。
4. 需要补充历史依据时，用 `python3 -B contextctl.py signals 经过筛选的材料.jsonl`。它替换本地候选资料集。只接收显式选择的 request、meeting、recording、session、post、comment。不要把聊天改标成其他来源。归属、时效和关联对象仍要通过 [证据规则](../src/ownership.py)。
5. 首次只运行 `python3 -B contextctl.py tick`，保持 notify_self 为 false。检查私有目录 state 下的状态文件。允许后可运行 serve 持续观察，reflect 单独复盘前一天。

默认上限、静默窗口和采集间隔在 [配置模板](../config.example.json)。用户明确反馈的效果和时机分开累计，未回复保持未知。运行时的发送前复核见 [proactive.py](../src/proactive.py)。所有时间按北京时间解释。

## macOS 后台任务

下列命令默认只打印预览。确定需要后，在对应命令末尾加 `--install`。安装会立即触发首次运行。不要把同一角色同时挂在多台机器。

```sh
python3 -B deploy/jobs.py sync
python3 -B deploy/jobs.py embed
python3 -B deploy/jobs.py tick
python3 -B deploy/jobs.py reflect
```

sync 运行在采集端，定期检查新消息并给历史回填分配时间。embed 在归档端分批建向量。tick 安装常驻观察服务。reflect 按主机本地日历午夜触发，请先把主机时区设为 Asia/Shanghai。休眠、退出登录、断网或模型不可用会延后工作。

在相关机器的数据目录创建空文件 PAUSE，可以暂停后续批次、主动判断和复盘。已发出的请求无法撤回。录音服务另行管理。更改配置后应重新启动对应任务。可用以下命令停止指定用户任务，替换最后的任务名即可。

```sh
launchctl bootout "gui/$(id -u)/local.context.jarvis.tick"
```

如需长期停用，再把对应任务的 plist 从用户 LaunchAgents 目录移到备份位置。排错时只查看必要的任务状态字段，不公开原始配置、服务日志和环境变量。
