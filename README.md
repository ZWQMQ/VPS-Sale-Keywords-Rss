# VPS-Sale-Keywords-Rss

多源 RSS 关键词监控 + AI 行情分析工具。 VPS / 主机交易帖，命中关键词后推送 Telegram，可选企业微信 webhook。

## 监控源

| 源 | 说明 |
|---|---|
| NodeSeek | `rss.nodeseek.com`（交易区，条目级过滤） |
| SB.SB | `/go/trade/atom.xml` |
| V2EX | 全站 feed（`all4all.xml`），按版块过滤到交易 |
| LowEndTalk | `Service Transfers` 分区 |
| NodeLoc | `n/trade` 节点 |

推送只保留交易版块；`feed_items` 历史库会先落各源拉到的条目（可能含少量非交易），
用于比价，不参与推送。

## 功能

- 关键词过滤（支持按源限定、正则模式、不区分大小写）
- 黑名单：命中即跳过，可按源限定，优先于关键词匹配
- AI 两段分析：概况 / 行情
  - 行情优先在 NodeSeek 站内搜索同款，其次 LowEndTalk，再回退本地历史库
  - 标题加价（`+200`、`溢价200`）识别为溢价而不是售价
  - 汇率只用于换算，不写进输出
  - 节日/促销名（黑五、Cyber Monday、双11 等）可作为购买日期，用于推算到期日与剩余价值；非本帖明写的日期标注“按节日推算”
  - 输出排版：概况与行情之间固定空一行；行情多于一条时一条一行，每条以完整链接结尾；整段结尾不加标点
- AI 推送方式可配置：默认与原帖合并；关闭后先推原帖，再单独推 AI 分析
- 结构化行情历史：`feed_items` 保存每次拉到的标题与摘要（含未命中），供后续比价
- 按月归档：热库只留近期数据，历史条目按 `first_seen` 月份写入 `data/archive/YYYY/MM/feed_items.db`；可配置保留 7 个月、3 年或永久
- 可选的归档频率：`hourly` / `daily` / `weekly` / `monthly`（自然月）或自定义秒数
- **溢价榜**：从最近的推送里挑出「溢价最离谱」的帖子，按天/周定时汇报；`/rank on|off|now` 随时开关和预览
- 范围查询：`/range` 和 `archive_cli.py` 可按时间范围查热库 + 归档；AI 比价历史也可单独限定天数
- 数据库拆分：配置库（关键词/黑名单/设置）与帖子库（feed_items/seen/notifications）分开，备份和归档互不影响
- 推送失败重试、单轮条数上限、溢出汇总
- **Telegram 限流自动让路**：收到 `RetryAfter` 时，短等（≤15s）后继续发；等待过长则本轮延后，不占用重试次数，也不会把帖子误标已见
- **SQLite WAL + 必要索引**：15s 轮询写入与归档、范围查询不互斥，避免 `database is locked`
- **维护任务节流**：`seen_posts` / `notifications` 清理按 `MAINTENANCE_INTERVAL_SECONDS` 执行，成功后才会记账
- 每源独立基线，新增源不会补推历史帖
- RSS 各源独立抓取，AI 分析与推送在后台队列执行，慢源或慢模型不会阻塞其它源的抓取
- 推送队列按帖子去重，失败与任务取消时保留未发送项；溢出汇总遵守渠道开关
- 待发送状态落库，进程重启或崩溃后自动补发，不再依赖源 feed 重新发现

### 最新修复（dev，2026-12-12）

以下修复已进入 `dev`；此前发布的 Release 源码包不包含这些修改。

- **AI 日期与售价**：原帖明写的到期日保持不变，仅对标注推算的到期日做滚年处理；避免将外币、年份或配置数字误作人民币售价，替换售价时保留后续字段
- **主备恢复探测**：过期探测结果不会覆盖较新的主备切换状态
- **轮询与推送**：各源抓取与 AI/发送分开执行；去重覆盖待发送及发送中的帖子；发送失败或任务取消后，尚未标已见的条目保留到下一轮
- **Webhook**：同名配置使用唯一名称跟踪结果，避免覆盖其它渠道的发送状态
- **溢价榜**：统计完整时间窗口，取消 3000 条候选截断；失败渠道单独重试，已成功渠道不重复发送
- **迁移与归档**：迁移逐行核对全部字段，冲突时回滚复制并保留旧表；dry-run 只读；归档删除前比对快照，保留期间被更新的热库记录

### 最新修复（dev，2026-12-14）

- **AI 售价字段**：售价正则加左侧边界，避免把「续费价格」当成独立售价字段；原帖同时存在售价与续费价时不再互相覆盖
- **多渠道独立记账**：Telegram 与每个 webhook 端点分别记录结果，任一渠道失败不再算整帖成功；全部送达后才标已见
- **分开推送的 AI 消息**：正文在发送前落库，失败不再随帖子离开 feed 窗口而永久丢失，由补发任务补齐
- **待发送队列持久化**：新增 `delivery_queue`、`push_messages` 两张表，进程重启后自动补发；除轮询收尾外，每 30 秒兜底巡检一次
- **回归测试**：`tests/test_delivery_queue_v2.py`（7 项）覆盖售价字段与推送补发

## 部署（推荐：最新 Release）

生产环境请用 **Releases 里的最新版本**，版本号固定、随时可回滚，不会跟着开发分支漂移。

```bash
# 方式一：下载 release 源码包（把 v1.0.0 换成最新版本号）
curl -L -o rsshub.tar.gz \
  https://github.com/ZWQMQ/VPS-Sale-Keywords-Rss/archive/refs/tags/v1.0.0.tar.gz
tar -xzf rsshub.tar.gz && cd VPS-Sale-Keywords-Rss-1.0.0

# 方式二：按 tag 克隆
git clone --branch v1.0.0 --depth 1 \
  https://github.com/ZWQMQ/VPS-Sale-Keywords-Rss.git

cp .env.example .env   # 填入 TELEGRAM_BOT_TOKEN、ALLOWED_USER_ID、AI Key
docker compose up -d --build
docker logs -f rsshub
```

分支约定：`main` 只保留已发布版本，`dev` 是开发分支，功能验证通过后合并到 `main` 再打 tag 发版。
升级时换 tag 重新解包即可，`.env` 与 `data/` 不要覆盖。

> 只有想尝鲜未发布功能时才用 `dev` 分支：
>
> ```bash
> git clone --branch dev https://github.com/ZWQMQ/VPS-Sale-Keywords-Rss.git
> ```

## 关键配置

| 变量 | 默认 | 说明 |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | - | 必填，BotFather 获取 |
| `ALLOWED_USER_ID` | - | 必填，你的 Telegram 数字 ID，只有它能用命令 |
| `AI_BASE_URL` | - | OpenAI 兼容接口地址 |
| `AI_BACKUP_BASE_URL` | - | 备用 OpenAI 兼容接口地址 |
| `AI_BACKUP_API_KEY` | - | 备用接口密钥 |
| `AI_BACKUP_MODEL` | - | 备用模型名称，三项齐全才启用主备 |
| `AI_BACKUP_WEB_SEARCH` | false | 备用模型是否启用联网工具 |
| `AI_HEALTH_INTERVAL` | 300 | 使用备用时检查主模型的秒数，最小 60 秒 |
| `AI_API_KEY` | - | 接口密钥 |
| `POLL_INTERVAL` | 15 | 轮询间隔（秒） |
| `DATABASE_PATH` | `data/rsshub.db` | 配置库：关键词、黑名单、运行设置 |
| `POSTS_DB_PATH` | `data/posts.db` | 帖子库：feed_items、seen_posts、notifications |
| `AI_MODEL` | `deepseek-chat` | 模型名，如 `gpt-4o-mini` |
| `AI_MAX_TOKENS` | 900 | 输出上限；`.env.example` 示例 8000，推理型模型给少了会空输出 |
| `AI_WEB_SEARCH` | true | 是否让模型联网搜索 |
| `AI_MAX_BYTES` | 1250 | AI 正文上限（企业微信 text 2048 字节约束；webhook 现发 markdown_v2 上限 4096 字节） |
| `NOTIFY_FULLTEXT_MAX_CHARS` | 4000 | 抓到 NodeSeek/NodeLoc 原帖正文时推送摘要的字符上限；webhook 发送时再按 4000 字节截断（Telegram 保留 3000 字符保护）；RSS 摘要仍用 SUMMARY_MAX_CHARS |
| `AI_COMBINE_PUSH` | true | AI 是否与原帖合并推送；`false` = 先推原帖，再单独推 AI |
| `MAX_NOTIFICATIONS_PER_POLL` | 10 | 单轮最多推几条，超出走汇总 |
| `SEEN_KEEP_DAYS` | 180 | 已见记录保留天数，需大于源 feed 窗口 |
| `PUSH_MAX_RETRIES` | 3 | 推送失败最多重试几轮，超过后放弃并标已见（Telegram 限流不计入） |
| `ARCHIVE_ENABLED` | true | 是否启用按月归档；关闭后回退为直接删除 |
| `ARCHIVE_DIR` | `data/archive` | 归档目录，位于 `./data` 下会随 bind mount 持久化 |
| `ARCHIVE_RETENTION` | `7m` | 归档保留：`7m` / `3y` / `180d` / `forever` |
| `FEED_HOT_KEEP_DAYS` | 180 | 热库保留天数，需大于源 feed 窗口（LowEndTalk 约 95 天） |
| `FEED_LAST_SEEN_REFRESH_SECONDS` | 3600 | 同一帖子 `last_seen` 刷新间隔，减少重复写入 |
| `ARCHIVE_SCHEDULE` | daily | 归档频率：`hourly` / `daily` / `weekly` / `monthly`（按自然月），也可直接写秒数 |
| `ARCHIVE_INTERVAL_SECONDS` | 86400 | 未设 `ARCHIVE_SCHEDULE` 时的兜底间隔（秒） |
| `MAINTENANCE_INTERVAL_SECONDS` | 3600 | 常规清理（seen_posts / notifications）执行间隔（秒），避免每轮轮询都写库 |
| `AI_HISTORY_DAYS` | 180 | AI 比价历史范围（天），`0` = 不限 |
| `AI_HISTORY_MAX_ROWS` | 5000 | 单次历史查询上限 |

### 溢价榜

| 变量 | 默认 | 说明 |
|---|---|---|
| `RANK_ENABLED` | false | 是否开启；运行时也可用 `/rank on` 打开 |
| `RANK_SCHEDULE` | weekly | 频率：`daily` / `weekly`，也可直接写秒数（至少 3600） |
| `RANK_TIME` | 09:00 | 汇报时间（北京时间 `HH:MM`） |
| `RANK_WEEKDAY` | 1 | `weekly` 的星期，1=周一 … 7=周日 |
| `RANK_TOP_N` | 5 | 榜单取前几名 |
| `RANK_MIN_PREMIUM` | 50 | 溢价低于此金额不计入，过滤噪音 |
| `RANK_WINDOW_DAYS` | 0 | 统计窗口（天），`0` = 按频率自动（daily 1 天 / weekly 7 天） |

榜单只读 `notifications` 表里的标题，用正则识别「溢价400」「[+200]」「剩余价值+90」等写法，
**不调用 AI，零额外成本**；「剩余价值90元出」这种按原价卖的帖子不会被误判成溢价。

## 命令

```
【关键词】
/add <词> [源]        添加关键词，不写源则对所有源生效
/remove <词> [源]     删除关键词
/list                 列出关键词规则

【黑名单】
/block <词> [源]      命中即跳过，优先于关键词匹配
/unblock <词> [源]    移出黑名单
/blocks               列出黑名单

【运行】
/status               运行状态
/pause /resume        暂停或恢复推送
/history [N]          最近 N 条通知
/range <起> [止] [源]  按时间范围查历史（热库 + 归档）
/sources              订阅源详情
/testhook             测试 webhook 连通性

【溢价榜】
/rank                 查看开关与频率
/rank on / off        开启或关闭定时汇报
/rank now             立即生成一份榜单（不改调度）

【AI】
/ai                   查看 AI 配置与主备状态
/aitest [primary|backup]  测试主模型或备用模型（默认主模型）
/analyze <标题>       手工试分析一条
```

## 归档与保留

热库 `data/posts.db` 不再无限增长：`last_seen` 超过 `FEED_HOT_KEEP_DAYS` 的条目，会先写入
`data/archive/YYYY/MM/feed_items.db`，再从热库删除。仍在 feed 窗口内的条目不会被搬走，
因此不会出现“归档后又重新入库”的重复推送。

保留策略按整月删除：`7m` 表示保留最近 7 个月，边界月份保留；`forever` 不删除。
归档文件按月放进年/月文件夹，每月一个 SQLite 库；查询时只打开时间范围覆盖的月份，
单月损坏不影响其它月份。旧版平铺的 `feed_items_YYYY-MM.db` 会自动搬到新布局（读取也兼容旧文件）。

```bash
# 查看热库 / 各月归档体积
python archive_cli.py stats

# 立即归档超窗数据（默认 180 天）；--vacuum 会锁库，建议先停容器
python archive_cli.py archive --vacuum

# 按保留策略删除过期归档
python archive_cli.py purge

# 按范围查询（支持 YYYY-MM 或 YYYY-MM-DD）
python archive_cli.py query --from 2026-01 --to 2026-03 --source nodeseek --limit 20

# 标题关键词过滤
python archive_cli.py query --from 2026-01 --to 2026-06 --tokens halo,wawo
```

归档频率由 `ARCHIVE_SCHEDULE` 控制：`hourly` / `daily` / `weekly` / `monthly`，也可以直接写秒数
（如 `21600` = 6 小时）。`monthly` 按自然月判断——本月跑过一次就不再跑，不会因为“30 天”而漂移。
检查在每轮轮询结束后触发，不需要额外 cron。AI 分析用的历史由 `AI_HISTORY_DAYS` 限定，
并会同时查询热库和范围内的归档。

### 从单库拆分

旧版本所有表都在 `data/rsshub.db`。升级后先用脚本迁移（会先停容器）：

```bash
docker compose stop rsshub
docker run --rm -v "$PWD/data:/app/data" --env-file .env rsshub:latest \
  python migrate_split_db.py --apply
docker compose up -d
```

脚本会复制帖子表到 `data/posts.db`，逐表核对旧记录的全部字段，确认每条记录都已完整复制后，再删除旧库中的帖子表并 VACUUM；
如果遇到主键冲突或内容不一致，会回滚本次复制并保留旧表。加 `--keep-old` 可以只复制不删除。
不加 `--apply` 时为只读预览，不初始化表或创建帖子库；迁移前的配置库备份使用 SQLite backup API，包含 WAL 中已提交的数据。
如果跳过迁移直接启动，程序会检测到旧库里的 `feed_items` 而拒绝启动，避免空帖子库导致重复推送。
配置库备份会写到 `data/backups/`。

## 可靠性

**推送失败与限流**

- 普通发送异常：按 `2^N` 秒退避重试，本轮内最多 `PUSH_MAX_RETRIES` 次；仍失败则下轮再试，累计到上限后标已见并放弃该帖。Telegram 与每个 webhook 端点分开计数，互不影响。
- Telegram 限流（`RetryAfter`）：等待 ≤15 秒时直接等到点重发，且**不消耗**重试次数；等待超过 15 秒时本轮放弃，进入限流窗口，窗口内所有失败都**不累计**重试次数，避免帖子被“重试到放弃”而静默丢失。
- 慢源的抓取任务可跨轮询继续，其它源独立收集结果；AI 与发送使用后台队列，不占用 RSS 抓取的等待时间。
- 队列按帖子键去重，未发送成功的条目在下一轮重试，即使已离开源 feed 窗口也可继续发送。待发送状态写入 SQLite（`delivery_queue`、`push_messages`），进程重启后自动补发；正文在首次发送前冻结，重试不会读到被改写过的帖子。

**AI 失败可见性**

AI 返回空时不会静默跳过，日志里能看到具体原因：

```text
AI 请求未拿到响应体，放弃: <标题>
AI 输出清洗后为空，丢弃: <标题>
AI 输出缺少段标，丢弃: ...
AI 分析失败 HTTP 429: ...
[AI] 未生成分析，仅保留原帖推送: <标题>
```

**数据一致性**

- 归档“先写归档、再删热库”，删除时核对原记录全部字段，期间被刷新或修改的记录继续留在热库；两边的重复记录在查询时按 `post_key` 去重。
- 两个库都启用 WAL，配置库 `busy_timeout` 10 秒、帖子库 15 秒。
- 清理任务的时间戳只在事务提交成功后写入，失败不会导致接下来一小时都被跳过。

## 匹配规则

- **黑名单优先**：帖子先过黑名单，命中就标记已见、直接跳过，不参与关键词匹配。
- **链接不计入**：正文里的 URL 会先剔除，链接里的字符不会触发关键词。
- **短词要词边界**：`rn`、`ccs`、`cdt` 这类不超过 3 个字母的英文关键词必须独立成词，不会命中 `torna**rn**o`、`beauha**rn**ois` 里的片段。
- **4 位品牌词按包含匹配**：`halo`、`wawo` 这类 4 位品牌词不加词边界，因此 `halocloud`、`wawo59` 能命中；`greencloud` 等更长品牌词同样按包含匹配。
- **中文品牌可识别**：`绿云`、`搬瓦工` 等中文品牌与 `hosthatch`、`racknerd` 等英文品牌同等对待，用于匹配本地行情历史。
- **单字黑名单只看标题**：`收` 这类单字中文黑名单只在标题里判定，正文里的「接收方」「回收」不会把正常出售帖误杀；多字规则仍按标题 + 正文匹配。


## 目录

```
main.py     入口与调度
bot.py      命令处理、轮询、推送
monitor.py  feed 拉取与匹配
ai.py       AI 分析与输出清洗
storage.py  SQLite 存储
archive.py  feed_items 按月归档与范围查询
archive_cli.py  归档维护 / 查询 CLI
rank.py     溢价榜：解析溢价、排序、定时汇报
migrate_split_db.py  单库 → 配置库 + 帖子库迁移
webhook.py  企业微信/通用 webhook 转发
```

### AI 主备切换

主模型继续使用现有 `AI_BASE_URL`、`AI_API_KEY`、`AI_MODEL`。在服务器的 `.env` 中设置 `AI_BACKUP_BASE_URL`、`AI_BACKUP_API_KEY`、`AI_BACKUP_MODEL` 三项，再用 `docker compose up -d --force-recreate` 重建容器以加载配置。可通过 `/start` 查看主备是否启用、当前主备状态，通过 `/ai` 查看备用模型名及检查间隔；`/aitest` 默认检查主模型，`/aitest backup` 检查备用模型；测试使用真实分析请求并产生 API 消耗。配置备用地址、密钥和模型后，主模型分析失败时立即用备用模型重试；备用成功才切换并通知。使用备用期间默认每 5 分钟用真实分析请求检查主模型，成功后切回并通知。检查会产生正常 API 消耗；探测验证格式和工具配置，但不能保证对所有帖子都成功。备用失败时输出主备错误，保留原帖。两家接口均需兼容 OpenAI 的 `/chat/completions`；`AI_BACKUP_WEB_SEARCH` 应按备用厂商支持情况配置。切换状态保存在进程内，重启后重新从主模型开始；切换通知持久化到配置库，Telegram 与 webhook 分别记录发送状态，失败按指数退避重试（最长 15 分钟一次），单个渠道故障不影响其它事件和渠道；极端情况下重试可能造成重复通知。未配置备用时行为与原来一致。不要将真实密钥提交到仓库。
