# 📡 VPS-Sale-Keywords-Rss

> 多源 RSS 关键词监控 + AI 行情分析工具。VPS / 主机交易帖命中关键词后推送 Telegram，可选企业微信与通用 Webhook。

[![Python](https://img.shields.io/badge/Python-3.12-blue.svg)](https://www.python.org/)
[![Docker](https://img.shields.io/badge/Docker-Compose-2496ED.svg?logo=docker&logoColor=white)](https://docs.docker.com/compose/)
[![SQLite](https://img.shields.io/badge/Database-SQLite-003B57.svg?logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![Telegram](https://img.shields.io/badge/Push-Telegram%20%2F%20Webhook-26A5E4.svg?logo=telegram&logoColor=white)](https://core.telegram.org/bots)

## 选择推送方式

在 Telegram 中向 Bot 发送下列命令。想尽快看到交易帖，选分开推送。想把原帖和行情放在一起看，选合并推送。

| 命令 | 效果 |
| --- | --- |
| `/combine` | 查看当前方式，不修改设置 |
| `/combine on` | 等待 AI 分析完成后，将原帖和分析合并推送 |
| `/combine off` | 先推原帖，送达后再追加带标题和链接的 AI 分析 |

仅 `ALLOWED_USER_ID` 指定的用户可以切换。设置对 Telegram 和 Webhook 同时生效，**从下一条新入队的帖子开始应用**。已入队的帖子沿用原方式。选择保存在 SQLite 配置库中，重启后保留，优先于 `AI_COMBINE_PUSH`。

`/combine` 只控制消息如何发送。未启用 AI 时只发原帖。合并模式下，Telegram 会在必要时缩短原帖摘要，为分析留出空间。企业微信长消息可能分成多条。

## ✨ 特性

- 🔍 **多源监控**：聚合 NodeSeek、SB.SB、V2EX、LowEndTalk、NodeLoc 交易信息
- 🎯 **关键词规则**：支持按源限定、正则模式、不区分大小写；黑名单优先匹配
- 🤖 **AI 行情分析**：生成「概况 / 行情」两段分析，支持主备模型自动切换
- 📨 **多渠道推送**：Telegram + 企业微信 `markdown_v2` + 通用 Webhook，各渠道独立记账
- 📝 **原帖正文抓取**：抓取 NodeSeek / NodeLoc 原帖正文用于通知与 AI 分析，失败自动回退 RSS 摘要
- 🧹 **检测报告清洗** 支持过滤 xykt、Check.Place 体检报告和正文末尾的 YABS、SICK、NodeQuality 跑分内容
- 📊 **表格保留**：原帖中的 HTML 表格转为 Markdown 表格，不再把表格拆成一格一行；Telegram 端自动转成紧凑列表并用等宽代码块包裹（表头只显示一次，每条数据两行，适配手机窄屏），企业微信 / 通用 Webhook 保留 Markdown 表格
- 📦 **按月归档**：热库只保留近期数据，历史条目按月份自动归档到独立 SQLite 库
- 🏆 **溢价榜**：定时汇总近期高溢价帖子，不调用 AI、零额外成本
- 🛡 **可靠推送**：失败重试、Telegram 限流让路、待发送队列持久化、进程重启自动补发
- 🐳 **Docker 部署**：单容器运行，配置与数据使用本地文件持久化

## 📡 监控源

| 源 | Feed | 说明 |
| --- | --- | --- |
| NodeSeek | `rss.nodeseek.com` | 交易区，条目级过滤 |
| SB.SB | `/go/trade/atom.xml` | 交易区 |
| V2EX | `all4all.xml` | 二手交易节点 |
| LowEndTalk | `Service Transfers` feed | 交易区 |
| NodeLoc | `n/trade` feed | 交易节点 |

默认优先监控交易区。若订阅源混入非目标版块的帖子，只用标题匹配关键词，摘要里的商家名、品牌名不会触发；标题命中后统一交给 AI 交易门禁复判，只有 AI 判断为 `trade` 且置信度达到阈值才继续推送。交易版块内仍直接匹配标题和摘要。因此「开出的阿里云 CDT」不会被当成出售，非交易版块里带「出」「转让」字样的标题也不能绕过 AI。 “有没有放出过”和“多少能收到”这类讨论或求购询问直接跳过。带 TQ/NQ/留档 等测试报告标记且无买卖动词的帖子不参与跨版块复判；出售帖附带测试链接仍保留。多标签条目采用首个能识别的版块。历史库会保存抓取到的条目，供后续比价。

首次接入某个源时，Bot 用第一批非空结果建立基线，不补推历史帖。各源并发抓取并复用 HTTP 连接。正常空订阅与请求失败、无效 XML、HTML 错误页分开处理。可用 `/sources` 查看本次启动以来各源最近成功和失败的时间、条目数及连续失败次数。

## 🚀 快速开始

### 环境要求

- Docker 与 Docker Compose（推荐部署方式）
- 可选：Python 3.12（本地运行 / 运行脚本）

### Docker 部署

```bash
# 下载 v2.0.0 Release 源码包
curl -L -o rsshub.tar.gz \
  https://github.com/ZWQMQ/VPS-Sale-Keywords-Rss/archive/refs/tags/v2.0.0.tar.gz
tar -xzf rsshub.tar.gz && cd VPS-Sale-Keywords-Rss-2.0.0

# 或按 tag 克隆
git clone --branch v2.0.0 --depth 1 \
  https://github.com/ZWQMQ/VPS-Sale-Keywords-Rss.git
cd VPS-Sale-Keywords-Rss

cp .env.example .env
# 编辑 .env：至少填写 TELEGRAM_BOT_TOKEN、ALLOWED_USER_ID
# 只要 RSS 提醒时，设置 AI_ENABLED=false
# 使用 AI 时，设置 AI_ENABLED=true 并填写 AI_BASE_URL、AI_API_KEY 和 AI_MODEL

docker compose config -q
docker compose up -d --build --wait
docker compose ps
docker logs -f rsshub
```

启动后 Bot 每 `POLL_INTERVAL` 秒（默认 15 秒）检查一次订阅源，只有 `ALLOWED_USER_ID` 对应的 Telegram 用户可以使用命令。

首次使用时向 Bot 发送 `/start`，再用 `/add taxi` 添加全局关键词，或用 `/add 大盘 nodeseek` 限定来源。用 `/list` 核对规则，`/status` 查看运行状态，`/combine` 确认推送方式。

`main` 分支对应稳定发布，当前版本为 `v2.0.0`；日常开发在 `dev` 分支。升级时保留 `.env` 和 `data/`，切换到新的 Release tag 后重新构建并启动。使用 `docker compose config -q` 可校验配置且不打印密钥。

### 本地运行

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
python -m pip install --require-hashes -r requirements.lock
cp .env.example .env
# 按上面的 Docker 部署说明填写 Telegram 和 AI 配置
python main.py
```

## ⚙️ 关键配置

可从 [.env.example](.env.example) 开始配置。下表列出代码默认值，示例文件中显式填写的值会覆盖默认值。

### Telegram 与基础配置

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | - | Telegram Bot Token（BotFather 获取） |
| `ALLOWED_USER_ID` | - | 允许使用命令的 Telegram 数字 ID，也是推送目标 |
| `POLL_INTERVAL` | 15 | 轮询间隔（秒） |
| `RSS_TIMEOUT` | 30 | 单次订阅请求超时，允许 2–180 秒 |
| `RSS_FAIL_ALERT_THRESHOLD` | 4 | 单个源连续失败达到此次数时告警，恢复后通知 |
| `MAX_NOTIFICATIONS_PER_POLL` | 10 | 单轮最多推几条，超出走汇总 |
| `PUSH_MAX_RETRIES` | 3 | 推送失败最多重试几轮，超过后放弃并标已见（Telegram 限流不计入） |
| `DATABASE_PATH` | `data/rsshub.db` | 配置库：关键词、黑名单、运行设置 |
| `POSTS_DB_PATH` | `data/posts.db` | 帖子库：feed_items、seen_posts、notifications |

### 自定义订阅源

`SOURCES_JSON` 会替换默认源列表。每个源使用唯一的 `key`。支持 `?category=` 的自定义源可用 `category_slugs` 把标准版块名映射到站点参数。下例向示例站点请求 `?category=sales`，使用前请替换网址。若返回值带有版块标签，标签也需能被程序识别。

```env
SOURCES_JSON='[{"key":"demo","name":"Demo","feed_url":"https://example.com/rss","category_param":true,"default_category":"trade","category_slugs":{"trade":"sales"}}]'
```

若 URL 本身已限定交易区，使用 `"category_param":false` 和 `"default_category":"trade"` 即可。重复的源标识、无效地址和缺失的默认版块映射会在启动校验时报错。

### AI 分析

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `AI_ENABLED` | `.env.example` 为 true（代码默认 false） | 是否启用 AI 分析 |
| `AI_BASE_URL` | `https://api.deepseek.com/v1` | OpenAI 兼容接口地址，示例文件中留空，启用 AI 时需填写 |
| `AI_API_KEY` | - | 接口密钥 |
| `AI_MODEL` | `deepseek-chat` | 模型名称 |
| `AI_MAX_TOKENS` | 900 | 输出 token 上限；`.env.example` 示例为 8000 |
| `AI_TIMEOUT` | 90 | 单次 AI 请求超时秒数，示例为 120 |
| `AI_MAX_BYTES` | 2000 | AI 分析正文的字节上限 |
| `AI_WEB_SEARCH` | true | 是否允许模型联网搜索 |
| `AI_COMBINE_PUSH` | true | 尚未用 `/combine on` 或 `/combine off` 保存偏好时的初始方式 |
| `AI_HISTORY_DAYS` | 180 | AI 比价历史范围（天），`0` = 不限 |
| `AI_HISTORY_MAX_ROWS` | 5000 | 单次历史查询上限 |

#### AI 主备切换

配置 `AI_BACKUP_BASE_URL`、`AI_BACKUP_API_KEY`、`AI_BACKUP_MODEL` 三项后启用主备：

- 主模型失败时立即用备用模型重试；备用成功后才切换并通知
- 使用备用期间每 `AI_HEALTH_INTERVAL` 秒（默认 300，最小 60）用真实分析请求检查主模型，成功后切回
- `AI_BACKUP_WEB_SEARCH`（默认 false）按备用厂商能力开启
- 可通过 `/start`、`/ai` 查看状态，`/aitest [primary|backup]` 测试模型
- 主备切换状态保存在进程内，重启后从主模型开始；切换通知持久化并按渠道重试
- 主备接口均需兼容 OpenAI `/chat/completions`

### Webhook 推送

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `WECOM_WEBHOOK_URL` | - | 企业微信群机器人 Webhook，可填多个（逗号或换行分隔） |
| `WEBHOOK_URLS` | - | 通用 Webhook；支持逗号/换行分隔或 JSON 数组配置 `name` / `type` / `url` |

- 企业微信接收 `markdown_v2` 消息，原帖和 AI 通知按 UTF-8 每片最多 4000 字节发送
- 通用 Webhook 接收 `{"text": "..."}`，与 Telegram 独立记账、独立重试
- 企业微信与通用 Webhook 的发送失败不会影响 Telegram 推送

**Webhook 配置示例：**

```env
WECOM_WEBHOOK_URL=https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=YOUR_KEY
WEBHOOK_URLS=https://example.com/webhook
# 或：
# WEBHOOK_URLS=[{"name":"myhook","type":"generic","url":"https://example.com/webhook"}]
```

### 摘要与推送内容

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `SUMMARY_ENABLED` | true | 是否在通知中附带帖子摘要 |
| `SUMMARY_MAX_CHARS` | 200 | RSS 摘要的字符上限，示例为 180 |
| `NOTIFY_FULLTEXT_MAX_CHARS` | 4000 | NodeSeek / NodeLoc 原帖正文上限，Telegram 正文另有 3000 字符限制 |

### 归档与保留

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `ARCHIVE_ENABLED` | true | 是否启用按月归档；关闭后回退为直接删除 |
| `ARCHIVE_DIR` | `data/archive` | 归档目录，位于 `./data` 下会随 bind mount 持久化 |
| `ARCHIVE_RETENTION` | `7m` | 归档保留：`7m` / `3y` / `180d` / `forever` |
| `FEED_HOT_KEEP_DAYS` | 180 | 热库保留天数，需大于源 feed 窗口（LowEndTalk 约 95 天） |
| `FEED_LAST_SEEN_REFRESH_SECONDS` | 3600 | 同一帖子 `last_seen` 刷新间隔，减少重复写入 |
| `ARCHIVE_SCHEDULE` | daily | `hourly` / `daily` / `weekly` / `monthly`（自然月）或自定义秒数 |
| `ARCHIVE_INTERVAL_SECONDS` | 86400 | 未设置 `ARCHIVE_SCHEDULE` 时的兜底间隔（秒） |
| `ARCHIVE_BATCH_SIZE` | 5000 | 单批归档条数 |
| `MAINTENANCE_INTERVAL_SECONDS` | 3600 | 常规清理（seen_posts / notifications）执行间隔（秒） |

### 溢价榜

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `RANK_ENABLED` | false | 是否开启定时汇报；运行时可用 `/rank on` 打开 |
| `RANK_SCHEDULE` | weekly | `daily` / `weekly`，也可直接写秒数（至少 3600） |
| `RANK_TIME` | 09:00 | 汇报时间（北京时间 `HH:MM`） |
| `RANK_WEEKDAY` | 1 | `weekly` 的星期，1=周一 … 7=周日 |
| `RANK_TOP_N` | 5 | 榜单取前几名 |
| `RANK_MIN_PREMIUM` | 50 | 溢价低于此金额不计入 |
| `RANK_WINDOW_DAYS` | 0 | 统计窗口（天），`0` = 按频率自动（daily 1 天 / weekly 7 天） |

榜单只读取 `notifications` 表里的标题，用正则识别「溢价400」「[+200]」「剩余价值+90」等写法，不调用 AI；「剩余价值90元出」这种按原价卖的帖子不会被误判为溢价。

## 🤖 AI 分析说明

- 「概况」总结配置和报价，「行情」对比同款价格。有相关测试报告时可追加「评测」段，测评价格不作为交易报价
- 比价可参考本地历史和模型联网搜索结果，联网能力取决于接口及 `AI_WEB_SEARCH` 设置
- 标题加价（`+200`、`溢价200`）识别为溢价而不是售价
- 汇率只用于换算，不写进输出
- 节日/促销名（黑五、Cyber Monday、双11 等）可作为购买日期推算到期日与剩余价值；非本帖明写的日期标注「按节日推算」
- 排版：概况与行情之间固定空一行；行情多于一条时一条一行，每条以完整链接结尾；整段结尾不加标点
- NodeSeek / NodeLoc 原帖正文抓取失败时自动回退 RSS 摘要，不影响推送

## 💬 Telegram 命令

| 分类 | 命令 | 说明 |
| --- | --- | --- |
| 关键词 | `/add <词> [源]` | 添加关键词，不写源则对所有源生效 |
| 关键词 | `/remove <词> [源]` | 删除关键词 |
| 关键词 | `/list` | 列出关键词规则 |
| 黑名单 | `/block <词> [源]` | 命中即跳过，优先于关键词匹配 |
| 黑名单 | `/unblock <词> [源]` | 移出黑名单 |
| 黑名单 | `/blocks` | 列出黑名单 |
| 运行 | `/start` / `/help` | 查看命令帮助 |
| 运行 | `/status` | 查看轮询、推送方式和渠道状态 |
| 运行 | `/pause` / `/resume` | 暂停或恢复推送 |
| 运行 | `/history [N]` | 最近 N 条通知 |
| 运行 | `/range <起> [止] [源]` | 按时间范围查历史（热库 + 归档） |
| 运行 | `/sources` | 查看各源最近一次抓取结果和连续失败次数 |
| 推送 | `/push` | 查询 Telegram 和 Webhook 开关 |
| 推送 | `/push tg on` / `/push tg off` | 开启或关闭 Telegram 通知 |
| 推送 | `/push hook on` / `/push hook off` | 开启或关闭 Webhook 通知 |
| 推送 | `/combine` | 查询当前合并推送设置 |
| 推送 | `/combine on` / `/combine off` | 开启合并推送或改为先发原帖、后发分析 |
| 运行 | `/testhook` | 测试 webhook 连通性 |
| 溢价榜 | `/rank` | 查看开关与频率 |
| 溢价榜 | `/rank on` / `/rank off` | 开启或关闭定时汇报 |
| 溢价榜 | `/rank now` | 立即生成一份榜单（不改调度） |
| AI | `/ai` | 查看 AI 配置与主备状态 |
| AI | `/aitest [primary\|backup]` | 测试主模型或备用模型（默认主模型） |
| AI | `/analyze <标题>` | 手工试分析一条 |

## 🗂 归档与维护

### 健康检查与备份

Compose 每 30 秒检查轮询心跳和两个数据库的可读性。`healthy` 表示本地检查通过，单个外部源的状态请用 `/sources` 核对。默认资源上限为 384 MiB 内存、0.75 核 CPU 和 128 个进程，日志最多保留 3 个文件，每个 10 MiB。

```bash
# 查看容器和轮询状态
docker compose ps
docker compose exec -T rsshub cat /tmp/rsshub-poll.json

# 在线备份配置库和帖子库，再将最近一对完整备份恢复到临时目录校验
docker compose exec -T rsshub python backup_sqlite.py
docker compose exec -T rsshub python backup_sqlite.py --verify
```

备份默认写入 `data/backups/`，保留 7 天，预留 100 MiB 可用空间。可用 `BACKUP_DIR`、`BACKUP_RETENTION_DAYS` 和 `BACKUP_MIN_FREE_MB` 调整。**全新部署需在宿主机单独设置定时任务**，Compose 不会自动安装 cron。月归档及 `.env` 需另行保护。异地复制、恢复步骤和告警条件见 [运行维护指南](OPERATIONS.md)。

### 月度归档

热库 `data/posts.db` 不再无限增长：`last_seen` 超过 `FEED_HOT_KEEP_DAYS` 的条目会先写入 `data/archive/YYYY/MM/feed_items.db`，再从热库删除。仍在 feed 窗口内的条目不会被搬走，避免重复推送。

- 保留策略按整月删除：`7m` 保留最近 7 个月且保留边界月份；`forever` 不删除
- 归档文件按月放入年/月目录，每月一个 SQLite 库；查询只打开时间范围覆盖的月份
- 旧版平铺的 `feed_items_YYYY-MM.db` 会自动搬入新布局（读取兼容旧文件）

**归档 CLI：**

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

### 从单库拆分

旧版本所有表都在 `data/rsshub.db`。升级后先停容器再迁移：

```bash
docker compose stop rsshub
docker run --rm -v "$PWD/data:/app/data" --env-file .env rsshub:latest \
  python migrate_split_db.py --apply
docker compose up -d
```

脚本会复制帖子表到 `data/posts.db`，逐表核对全部字段后才删除旧库中的帖子表并 VACUUM；主键冲突或内容不一致会回滚并保留旧表。`--keep-old` 只复制不删除，不加 `--apply` 为只读预览。配置库备份写入 `data/backups/`。

## 🛡 可靠性与匹配规则

### 推送可靠性

- 普通通知按目标记录送达状态。超过单轮上限时，剩余帖子按段汇总，部分失败时只向缺少相应条目的目标补发。外部接口已接收但没有返回确认时，仍可能重复送达
- 关键词删除后立即停止推送：已匹配但尚未发出、正在 AI 分析或等待补发的通知会在发送前重新核对当前启用关键词，全部命中词已删除则取消推送并清理队列
- Telegram 收到 `RetryAfter`：等待 ≤15 秒直接重发且不消耗重试次数；等待更久则本轮延后，不累计失败次数
- 各源独立抓取，AI 分析与推送在后台队列执行，慢源或慢模型不阻塞其它源
- 去重覆盖待发送与发送中的帖子；待发送状态落库（`delivery_queue`、`push_messages`），重启后自动补发，正文首次发送前冻结
- 归档「先写归档、再删热库」，删除前核对原记录全部字段；两库均启用 WAL，配置库 `busy_timeout` 10 秒、帖子库 15 秒
- 清理任务时间戳只在事务提交成功后写入；维护任务按 `MAINTENANCE_INTERVAL_SECONDS` 节流

### 匹配规则

- **黑名单优先**：帖子先过黑名单，命中就标记已见并跳过
- **求购问句不算出售**：标题问别人「有出…的吗」「有人出…吗」「有没有人出/卖…」「…出吗」等询卖问句，或喊话「可以出给我」「出我一台」，以及英文 `WTB` / `want to buy` 时直接跳过，不推送也不做 AI 分析；卖家反问「有人要吗」「有收的吗」仍按出售帖处理
- **非交易版块必须经 AI 复判**：只用标题命中关键词，摘要不参与；标题命中后交给 AI 交易门禁判断，不会因「出」「转让」等字样直接放行；带 `[TQ]`、`[NQ]`、`NodeQuality`、`TCPQuality`、晚高峰复测、测速报告、留档等标记且标题无买卖动词的测试报告在门禁前直接排除；出售帖附带测试链接仍保留
- **链接过滤** 标题和 RSS 摘要先移除 HTTP、HTTPS 及 `www.` 链接，再匹配关键词和黑名单
- **正则规则** 保存时校验语法，单次正则匹配超时按未命中处理
- **短词词边界**：`rn`、`ccs`、`cdt` 等 ≤3 个字母的英文关键词必须独立成词；邮箱、域名中的点/@/_/- 视为词内字符，`cc` 不会命中 `q10.cc.cd`
- **4 位品牌词按包含匹配**：`halo`、`wawo`、`greencloud` 等按包含匹配
- **中文品牌可识别**：`绿云`、`搬瓦工` 等同英文品牌用于匹配本地行情历史
- **单字中文黑名单只看标题**：`收` 这类单字只在标题判定，多字规则仍按标题 + 正文匹配

### AI 失败可见性

AI 返回空时不会静默跳过，日志中会输出具体原因，例如：

```text
AI 请求未拿到响应体，放弃: <标题>
AI 输出清洗后为空，丢弃: <标题>
AI 输出缺少段标，丢弃: ...
AI 分析失败 HTTP 429: ...
[AI] 未生成分析，仅保留原帖推送: <标题>
```

## 测试与持续集成

安装锁定依赖后，在项目根目录运行 `python -m unittest discover -s tests`。向 `dev` 推送或发起以 `dev` 为目标的拉取请求时，[GitHub Actions](.github/workflows/verify.yml) 会校验 Python 和 Compose 配置、构建镜像、在断网容器里运行测试及健康检查，并用 `pip-audit` 扫描依赖。工作流不直接部署生产服务。

## 📁 项目结构

```text
main.py                 入口与调度
bot.py                  Telegram 命令、轮询、推送
monitor.py              RSS 拉取、正文抓取与匹配
ai.py                   AI 分析、主备切换与输出清洗
storage.py              SQLite 存储
health.py               轮询心跳、数据库检查和资源告警
backup_sqlite.py        在线备份与隔离恢复验证
archive.py              feed_items 按月归档与范围查询
archive_cli.py          归档维护 / 查询 CLI
rank.py                 溢价榜：解析溢价、排序、定时汇报
migrate_split_db.py     单库 → 配置库 + 帖子库迁移
webhook.py              企业微信 markdown_v2 / 通用 webhook 转发
tests/                  回归测试
```

## ❓ 常见问题

<details>
<summary><b>没有收到推送？</b></summary>

1. 确认 `.env` 里的 `TELEGRAM_BOT_TOKEN`、`ALLOWED_USER_ID` 正确，且 Bot 已与目标用户建立对话
2. 用 `/status`、`/sources`、`/push` 分别确认轮询、来源和渠道状态。若启用了合并推送，消息会等待分析完成。希望先收到原帖时发送 `/combine off`
3. 企业微信可先运行 `/testhook` 测试；若内容过长，注意 markdown_v2 消息体 4096 字节上限
4. 查看日志：`docker logs -f rsshub`
</details>

<details>
<summary><b>AI 没有生成分析？</b></summary>

检查 `AI_BASE_URL`、`AI_API_KEY`、`AI_MODEL` 是否有效，以及接口是否兼容 OpenAI `/chat/completions`；日志会显示空响应、清洗失败、HTTP 错误等具体原因。可在 Telegram 中运行 `/aitest`。
</details>

<details>
<summary><b>企业微信在微信里看不到内容？</b></summary>

先用 `/testhook` 检查连通性，再用 `/push` 确认渠道已开启。企业微信使用 `markdown_v2`，不同客户端的展示能力可能不同。较长的原帖或分析会分片发送。
</details>

<details>
<summary><b>启动时报旧库包含 feed_items？</b></summary>

这是旧版单库升级保护，按 [从单库拆分](#从单库拆分) 执行迁移脚本后再启动即可。
</details>

## 🙏 致谢

- [RSSHub](https://github.com/DIYgod/RSSHub) — 万物皆可 RSS
- [python-telegram-bot](https://github.com/python-telegram-bot/python-telegram-bot) — Telegram Bot 框架
- [aiohttp](https://docs.aiohttp.org/) — 异步 HTTP 客户端
- [feedparser](https://github.com/kurtmckee/feedparser) — RSS / Atom 解析
- [SQLite](https://www.sqlite.org/) — 本地数据存储
