# 把自己的资料接到 Jarvis

[总览](../README.md) · [同步原理](replication.md) · [录音与手机](recording.md) · [后台任务](operations.md)

## 从干净的本地档案开始

以下示例面向 macOS，归档也可用带 SQLite FTS5 和 trigram 的 Linux。建议 Python 3.11 至 3.14。运行目录必须在 Git 仓库之外。默认数据目录是 `~/.local/share/jarvis-context`，可以在运行前设置 `CONTEXT_HOME`。使用独立用户目录或加密磁盘，SQLite 文件本身没有应用层加密。

```sh
python3 -B contextctl.py demo
python3 -B contextctl.py init
```

第一条只用临时目录和虚构数据。第二条把模板复制到私有目录，生成归档实例标识 `archive.store_id`，保留已有文件。只在本地编辑这份副本。离线演练把 `wechat.account` 设成一个固定的演练标识，例如 `sandbox-owner`。以后接真实账号时请另选全新的目录。

```sh
python3 -B contextctl.py ingest examples/sample.jsonl
python3 -B contextctl.py map examples/meeting.json examples/meeting-map.json
python3 -B contextctl.py search 蓝桥评审 --exact --timeline
python3 -B contextctl.py status
```

按时间能找到群内提议、会议改期、录音里的转述、助手会话和补录的会议片段。取一项结果中的数字 `document` 执行 `python3 -B contextctl.py open 1`，用实际编号替换 1。结果会包含该检索片段的相邻原消息，注意终端的可见范围。

## 微信有三种接法

| 环境 | 入口 | 范围 |
| --- | --- | --- |
| 已有合法取得的结构化聊天导出 | `ingest` 或 `map` | 可移植，适用于不同工具。定期重导新增数据后按原消息键去重 |
| 已有兼容的授权 live 命令行 | `wechat` | 一次指定一个准确会话和一个日期区间 |
| 已有兼容的本地 live Python 扩展 | `sync`，可选 `bounds` | 账号核验、目录盘点、活跃度排序、按月回填、断点续传、增量检查 |

采集端使用 `wechat-cli live` 的只读接入方式。**这里的 live 是扩展接口**，不能假定任意发行版都包含相同命令和字段。本仓库提供调用端及校验代码，不分发第三方软件、客户端登录材料、密钥提取工具或本机私有扩展。如果已有读者工具只支持文件导出，直接走第一种。

### 1. 使用导出文件

[标准消息样例](../examples/sample.jsonl) 每行一条 JSON。至少包含以下字段。

| 字段 | 约定 |
| --- | --- |
| source | wechat、meeting、recording、session、post、comment、calendar、request |
| conversation / id | 稳定的会话键与会话内消息键，使用字符串。不同群重名也不能共用会话键 |
| at | 含时区的 ISO 8601 时间。中国本地时间用 +08:00 |
| author / mine | 显示名和布尔值。未经核实的发言者填 false |
| text / title | 正文必填。title 是可选会话名 |
| 其他字段 | 标准 JSONL 的附加字段随原记录保留。媒体不会自动下载或转写 |

如果已经有一份 JSON 对象数组，按照 [字段映射](../examples/meeting-map.json) 写一个本地映射，将 source 改成 wechat，把 fields 的值改成原表字段名。嵌套数组用 array_path 指明路径。整数时间戳需另给 timestamp_unit，支持 s 或 ms。每次导入一批有界的文件，映射和样本不要提交到 Git。

### 2. 定向查询一个微信会话

先在采集端确认账号已登录且工具支持授权读取。在私有配置写入经核实的本人标识 `wechat.account`。用该工具的联系人列表确定唯一会话 ID，重名时不要只凭显示名选人。

```sh
wechat-cli live doctor --json
wechat-cli live history --help
python3 -B contextctl.py wechat '会话ID' --since 2030-04-01 --until 2030-05-01
```

当前的 `wechat-cli live` 1.1.0 使用 `history`。在本机用 `wechat-cli live status --json` 核对来源，把 `meta.source_id` 写到私有配置的 `wechat.source_id`，保持 `live_directory` 为空。只用准确会话 ID。每页核对来源、会话、时间、发送者与分片覆盖，截断时按时间二分。单秒超过上限会停止。读取期间原库可能变化，不能证明云端历史完整。只在自己的终端查看状态，不要公开输出。

只有使用兼容旧清单合约的扩展才留空 `source_id`。此时[导入器](../src/ingest.py) 在私有临时目录读取 manifest.json 和 messages.jsonl。清单要能证明时间窗已读完、末页未截断、消息摘要与条数一致。snapshot 还须包含 live、account_wxid、talker、shards_discovered、shards_searched、databases_read 和各分片的 stat_fence_passed。若工具缺少证明字段，程序会拒收。不要伪造清单或关闭检查。

### 3. 开启全会话增量

仅当你有兼容扩展时，将 `wechat.live_directory` 指向其受信任的绝对目录。程序会在本机导入该目录的 Python 代码，务必事先审查。目录包含 wx_use_live.py 和你自行管理的 live-config.json。不会调用发送接口。

- [sync.py](../src/sync.py) 使用 Live 上下文、report_account、sessions、contacts、message_sources、history、meta 和 collect_export。定向查询也会优先走同一扩展，在同一读取上下文核对归属。
- 全量清单还依赖扩展的 db 元数据查询、消息分片目录、会话映射及当前表命名约定。正文只从分页接口取得。[bounds.py](../src/bounds.py) 仅统计分片条数和时间边界。
- 首次执行 `python3 -B contextctl.py sync`，再运行 `python3 -B contextctl.py bounds`。后者用于跳过空月份。后续由调度器多轮运行 sync。单次运行有时间预算，不表示已经读完。
- 默认活跃期目标 4 分钟、空闲期 10 分钟，重叠 5 分钟，补查窗口 48 小时。关机、休眠、网络和来源晚到会影响时效。状态和回执是判断覆盖的依据。

## 其他来源如何匹配

| 材料 | 操作 |
| --- | --- |
| 飞书会议与独立录音 | 取得自己有权访问的逐字稿，按会议、录音分别给稳定编号，用 map 映射每句的原时间与发言人。日历只用于时机核对 |
| Jarvis | 配置 assistant.transcript_db、assistant.device 后，在能只读访问录音库的机器运行 `python3 -B contextctl.py recordings --since 2030-04-01 --until 2030-05-01`。只读定稿，声纹结果不直接认作本人 |
| Codex 会话 | `python3 -B contextctl.py session '选定的会话.jsonl' --thread '稳定会话名'`。只提取 response_item 中的用户与助手文本，排除工具、系统事件和进度消息。事先确认正文允许归档 |
| 自有作品与评论 | 使用 ingest 或 map 导入 post、comment，区分作者与评论者。自己发布的内容不等于本人的经历。播放和评论计数可填 views、comments、previous |

`search` 使用关键词和可选的向量召回，按排名融合。可用 `--chat` 限定唯一会话，`--since` 和 `--until` 按北京时间左闭右开，`--exact` 仅查原词，`-n` 控制返回片段数。默认只返回少量命中。`--timeline` 展开命中片段的消息并按时间排序，最多保留最后 100 条，语义模式保留上下句。请用 open 核对完整内容。相似词不会自动合并联系人或跨平台身份。

## 本地语义检索

在归档端安装 Node.js 22 或 24 及 npm，执行 `npm install`。依赖版本见 [package.json](../package.json)。本地提供兼容 QMD 的 Qwen3-Embedding-0.6B-Q8_0.gguf，设置 `archive.embedding_model` 为模型文件的绝对路径。这里的向量表按 1024 维设计，同一库不要中途换模型。

```sh
python3 -B contextctl.py embed 128
python3 -B contextctl.py search '讨论的日期有没有变化' --timeline
```

未设置模型时，关键词查询仍然可用。已设置但运行环境不完整时，可显式加 --exact。向量采用本地精确余弦距离，查询耗时会随片段数增加。嵌入模块和原始 SQLite 分开设计，同一事务里校验内容指纹。

下一步可读 [双机连接和后台任务](operations.md)。

<a name="creator"></a>
## 自己的抖音作品和评论

[转换器](../src/creator.py) 只读明确选择的本人档案。先在私有环境中把已核实的作者标识放进 `JARVIS_CREATOR_ID`，核对 `manifest.json` 的 `sec_user_id`。输入目录需要以下结构。

- `data/normalized/videos.json` 是数组，包含 aweme_id、published_at 和 description。日期要带时区。
- 每个作品可有 `transcripts/作品编号/raw_text.txt` 和 `media/photos/作品编号/ocr.md`。发布文案、机器转写和图文识别分别标注。
- 可选的 `data/normalized/comments.jsonl` 每行含 aweme_id、comment_id、created_at、content。用 parent_comment_id 和 reply_to_reply_id 保留上下级关系。只有评论的 sec_uid 与本人一致才标为本人。

```sh
umask 077
python3 -B src/creator.py "$ARCHIVE" "$CONTEXT_HOME/creator-export.jsonl"
python3 -B contextctl.py ingest "$CONTEXT_HOME/creator-export.jsonl"
```

先设置私有档案路径 `ARCHIVE` 和已初始化的数据目录 `CONTEXT_HOME`。输出文件必须是新文件。该步骤只将已有材料放进检索库，不登录创作者中心，也不自动允许模型使用评论。
