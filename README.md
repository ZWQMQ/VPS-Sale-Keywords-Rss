# 📡 VPS-Sale-Keywords-Rss

> 多源 RSS 关键词监控 + AI 行情分析工具。VPS / 主机交易帖命中关键词后推送 Telegram，可选企业微信与通用 Webhook。

[![Python](https://img.shields.io/badge/Python-3.12-blue.svg)](https://www.python.org/)
[![Docker](https://img.shields.io/badge/Docker-Compose-2496ED.svg?logo=docker&logoColor=white)](https://docs.docker.com/compose/)
[![SQLite](https://img.shields.io/badge/Database-SQLite-003B57.svg?logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![Telegram](https://img.shields.io/badge/Push-Telegram%20%2F%20Webhook-26A5E4.svg?logo=telegram&logoColor=white)](https://core.telegram.org/bots)

## ✨ 特性

- 🔍 **多源监控**：聚合 NodeSeek、SB.SB、V2EX、LowEndTalk、NodeLoc 交易信息
- 🎯 **关键词规则**：支持按源限定、正则模式、不区分大小写；黑名单优先匹配
- 🤖 **AI 行情分析**：生成「概况 / 行情」两段分析，支持主备模型自动切换
- 📨 **多渠道推送**：Telegram + 企业微信 `markdown_v2` + 通用 Webhook，各渠道独立记账
- 📝 **原帖正文抓取**：抓取 NodeSeek / NodeLoc 原帖正文用于通知与 AI 分析，失败自动回退 RSS 摘要
- 🧹 **检测报告清洗**：自动丢弃 xykt / Check.Place 系列长篇硬件、IP、网络体检报告，只保留交易描述与其余正文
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
| V2EX | `all4all.xml` | 全站 feed，按版块过滤到交易 |
| LowEndTalk | `Service Transfers` feed | 交易区 |
| NodeLoc | `n/trade` feed | 交易节点 |

推送只保留交易版块。`feed_items` 历史库会先落各源拉到的条目（可能含少量非交易），用于比价，不参与推送。

## 🚀 快速开始

### 环境要求

- Docker 与 Docker Compose（推荐部署方式）
- 可选：Python 3.12（本地运行 / 运行脚本）

### Docker 部署

```bash
git clone --branch dev https://github.com/ZWQMQ/VPS-Sale-Keywords-Rss.git
cd VPS-Sale-Keywords-Rss

cp .env.example .env
# 编辑 .env：至少填写 TELEGRAM_BOT_TOKEN、ALLOWED_USER_ID
# 如需 AI 分析，填写 AI_BASE_URL / AI_API_KEY / AI_MODEL

docker compose up -d --build
docker logs -f rsshub
```

启动后 Bot 每 `POLL_INTERVAL` 秒（默认 15 秒）检查一次订阅源，只有 `ALLOWED_USER_ID` 对应的 Telegram 用户可以使用命令。

> 分支说明：`main` 只保留已发布版本，`dev` 是开发分支。生产环境建议使用 Releases 中的 tag；升级时换版本重新部署即可，**不要覆盖 `.env` 与 `data/`**。

### 本地运行

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
python main.py
```

## ⚙️ 关键配置

完整变量列表见 [.env.example](.env.example)。

### Telegram 与基础配置

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | - | Telegram Bot Token（BotFather 获取） |
| `ALLOWED_USER_ID` | - | 允许使用命令的 Telegram 数字 ID，也是推送目标 |
| `POLL_INTERVAL` | 15 | 轮询间隔（秒） |
| `MAX_NOTIFICATIONS_PER_POLL` | 10 | 单轮最多推几条，超出走汇总 |
| `PUSH_MAX_RETRIES` | 3 | 推送失败最多重试几轮，超过后放弃并标已见（Telegram 限流不计入） |
| `DATABASE_PATH` | `data/rsshub.db` | 配置库：关键词、黑名单、运行设置 |
| `POSTS_DB_PATH` | `data/posts.db` | 帖子库：feed_items、seen_posts、notifications |

### AI 分析

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `AI_ENABLED` | `.env.example` 为 true（代码默认 false） | 是否启用 AI 分析 |
| `AI_BASE_URL` | - | OpenAI 兼容接口地址 |
| `AI_API_KEY` | - | 接口密钥 |
| `AI_MODEL` | `deepseek-chat` | 模型名称 |
| `AI_MAX_TOKENS` | 900 | 输出 token 上限；`.env.example` 示例为 8000 |
| `AI_MAX_BYTES` | 1250 | AI 分析正文的字节上限 |
| `AI_WEB_SEARCH` | true | 是否允许模型联网搜索 |
| `AI_COMBINE_PUSH` | true | 是否与原帖合并推送；`false` = 先推原帖，再单独推 AI |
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

- 企业微信接收 `markdown_v2` 消息，单条消息体上限 4096 字节；程序按 4000 字节安全截断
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
| `SUMMARY_MAX_CHARS` | 180 | RSS 摘要的字符上限（无正文可抓时） |
| `NOTIFY_FULLTEXT_MAX_CHARS` | 4000 | 抓到 NodeSeek / NodeLoc 原帖正文时的摘要字符上限；webhook 发送时再按 4000 字节截断，Telegram 保留 3000 字符保护 |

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

- 分析分为「概况 / 行情」两段：概况总结配置与卖家信息，行情对比同款价格
- 行情优先在 NodeSeek 站内搜索同款，其次 LowEndTalk，再回退本地历史库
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
| 运行 | `/status` | 运行状态 |
| 运行 | `/pause` / `/resume` | 暂停或恢复推送 |
| 运行 | `/history [N]` | 最近 N 条通知 |
| 运行 | `/range <起> [止] [源]` | 按时间范围查历史（热库 + 归档） |
| 运行 | `/sources` | 订阅源详情 |
| 运行 | `/testhook` | 测试 webhook 连通性 |
| 溢价榜 | `/rank` | 查看开关与频率 |
| 溢价榜 | `/rank on` / `/rank off` | 开启或关闭定时汇报 |
| 溢价榜 | `/rank now` | 立即生成一份榜单（不改调度） |
| AI | `/ai` | 查看 AI 配置与主备状态 |
| AI | `/aitest [primary\|backup]` | 测试主模型或备用模型（默认主模型） |
| AI | `/analyze <标题>` | 手工试分析一条 |

## 🗂 归档与维护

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

- 普通发送异常按 `2^N` 秒退避重试，单轮最多 `PUSH_MAX_RETRIES` 次；Telegram 与每个 webhook 端点分开计数
- 关键词删除后立即停止推送：已匹配但尚未发出、正在 AI 分析或等待补发的通知会在发送前重新核对当前启用关键词，全部命中词已删除则取消推送并清理队列
- Telegram 收到 `RetryAfter`：等待 ≤15 秒直接重发且不消耗重试次数；等待更久则本轮延后，不累计失败次数
- 各源独立抓取，AI 分析与推送在后台队列执行，慢源或慢模型不阻塞其它源
- 去重覆盖待发送与发送中的帖子；待发送状态落库（`delivery_queue`、`push_messages`），重启后自动补发，正文首次发送前冻结
- 归档「先写归档、再删热库」，删除前核对原记录全部字段；两库均启用 WAL，配置库 `busy_timeout` 10 秒、帖子库 15 秒
- 清理任务时间戳只在事务提交成功后写入；维护任务按 `MAINTENANCE_INTERVAL_SECONDS` 节流

### 匹配规则

- **黑名单优先**：帖子先过黑名单，命中就标记已见并跳过
- **链接不计入**：正文 URL 会先剔除，链接里的字符不会触发关键词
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

## 📁 项目结构

```text
main.py                 入口与调度
bot.py                  Telegram 命令、轮询、推送
monitor.py              RSS 拉取、正文抓取与匹配
ai.py                   AI 分析、主备切换与输出清洗
storage.py              SQLite 存储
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
2. 检查是否被 `/pause` 暂停、或关键词未命中 / 被黑名单拦截
3. 企业微信可先运行 `/testhook` 测试；若内容过长，注意 markdown_v2 消息体 4096 字节上限
4. 查看日志：`docker logs -f rsshub`
</details>

<details>
<summary><b>AI 没有生成分析？</b></summary>

检查 `AI_BASE_URL`、`AI_API_KEY`、`AI_MODEL` 是否有效，以及接口是否兼容 OpenAI `/chat/completions`；日志会显示空响应、清洗失败、HTTP 错误等具体原因。可在 Telegram 中运行 `/aitest`。
</details>

<details>
<summary><b>企业微信在微信里看不到内容？</b></summary>

企业微信 Webhook 使用的是 `markdown_v2` 消息类型；普通 `text` / `markdown` 在微信侧的展示限制不同。消息长度也受 4096 字节上限约束，程序会在发送前按字节截断。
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
