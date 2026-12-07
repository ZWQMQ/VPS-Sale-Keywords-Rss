# VPS-Sale-Keywords-Rss

多源 RSS 关键词监控 + AI 行情分析工具。 VPS / 主机交易帖，命中关键词后推送 Telegram，可选企业微信 webhook。

## 功能

- 多订阅源轮询（NodeSeek、SB.SB、V2EX、LowEndTalk、NodeLoc）
- 关键词过滤（支持按源限定、正则模式、不区分大小写）
- 黑名单：命中即跳过，可按源限定，优先于关键词匹配
- AI 两段分析：概况 / 行情
  - 行情优先在 NodeSeek 站内搜索同款，其次 LowEndTalk，再回退本地历史库
  - 标题加价（`+200`、`溢价200`）识别为溢价而不是售价
  - 汇率只用于换算，不写进输出
  - 节日/促销名（黑五、Cyber Monday、双11 等）可作为购买日期，用于推算到期日与剩余价值；非本帖明写的日期标注“按节日推算”
  - 输出排版：行情多于一条时一条一行，每条以完整链接结尾；整段结尾不加标点
- AI 推送方式可配置：默认与原帖合并；关闭后先推原帖，再单独推 AI 分析
- 结构化行情历史：`feed_items` 保存每次拉到的标题与摘要（含未命中），供后续比价
- 按月归档：热库只留近期数据，历史条目按 `first_seen` 月份写入 `data/archive/YYYY/MM/feed_items.db`；可配置保留 7 个月、3 年或永久
- 范围查询：`/range` 和 `archive_cli.py` 可按时间范围查热库 + 归档；AI 比价历史也可单独限定天数
- 数据库拆分：配置库（关键词/黑名单/设置）与帖子库（feed_items/seen/notifications）分开，备份和归档互不影响
- 推送失败重试、单轮条数上限、溢出汇总

## 快速开始

```bash
cp .env.example .env
# 编辑 .env，至少填 TELEGRAM_BOT_TOKEN、ALLOWED_USER_ID
pip install -r requirements.txt
python main.py
```

Docker：

```bash
docker compose up -d --build
docker compose logs -f
```

## 配置

| 变量 | 默认 | 说明 |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | — | Bot Token |
| `ALLOWED_USER_ID` | 0 | 允许使用的 Telegram 用户 ID |
| `POLL_INTERVAL` | 15 | 轮询间隔（秒） |
| `DATABASE_PATH` | `data/rsshub.db` | 配置库（关键词/黑名单/设置） |
| `POSTS_DB_PATH` | `data/posts.db` | 帖子库（feed_items/seen/notifications） |
| `MAX_NOTIFICATIONS_PER_POLL` | 10 | 单轮最多推送条数 |
| `RSS_FAIL_ALERT_THRESHOLD` | 4 | 连续失败多少次告警 |
| `SEEN_KEEP_DAYS` | 180 | 已见记录保留天数 |
| `PUSH_MAX_RETRIES` | 3 | 推送失败最多重试次数 |
| `SUMMARY_ENABLED` | true | 是否在推送里带摘要 |
| `SUMMARY_MAX_CHARS` | 200 | 摘要截断长度 |

### 归档

| 变量 | 默认 | 说明 |
|---|---|---|
| `ARCHIVE_ENABLED` | true | 是否启用归档 |
| `ARCHIVE_DIR` | `data/archive` | 归档根目录，按 `YYYY/MM` 分文件夹 |
| `ARCHIVE_RETENTION` | `7m` | 保留策略：`7m` / `3y` / `180d` / `forever` |
| `ARCHIVE_INTERVAL_SECONDS` | 3600 | 归档检查间隔（秒） |
| `ARCHIVE_BATCH_SIZE` | 5000 | 单批搬运条数 |
| `FEED_HOT_KEEP_DAYS` | `SEEN_KEEP_DAYS` | 热库保留天数 |
| `FEED_LAST_SEEN_REFRESH_SECONDS` | 3600 | 同一帖子 last_seen 刷新间隔 |

热库只保留 `FEED_HOT_KEEP_DAYS` 内的条目；超过的按月搬进 `data/archive/YYYY/MM/feed_items.db`。
`ARCHIVE_RETENTION` 到期后删除整月文件。归档检查按 `ARCHIVE_INTERVAL_SECONDS` 执行，不需要额外 cron。AI 分析用的历史由 `AI_HISTORY_DAYS` 限定，并会同时查询热库和范围内的归档。

### AI 分析

| 变量 | 默认 | 说明 |
|---|---|---|
| `AI_ENABLED` | false | 是否启用 AI 分析 |
| `AI_BASE_URL` | `https://api.deepseek.com/v1` | OpenAI 兼容接口地址 |
| `AI_API_KEY` | — | 接口密钥 |
| `AI_MODEL` | `deepseek-chat` | 模型名 |
| `AI_TIMEOUT` | 90 | 单次请求超时（秒） |
| `AI_MAX_TOKENS` | 900 | 输出 token 上限 |
| `AI_TEMPERATURE` | 0.3 | 温度 |
| `AI_WEB_SEARCH` | true | 服务端内置联网搜索 |
| `AI_FETCH_FULLTEXT` | true | 分析前抓原帖正文 |
| `AI_MAX_INPUT_CHARS` | 4000 | 送入 AI 的正文上限（0=不限） |
| `AI_MAX_BYTES` | 1250 | 推送文本字节上限（企微限制） |
| `AI_HISTORY_DAYS` | 180 | 比价历史时间范围（天，0=不限） |
| `AI_HISTORY_MAX_ROWS` | 5000 | 单次历史查询行数上限 |
| `AI_FALLBACK_NOTIFY` | true | AI 失败仍推原帖 |
| `AI_COMBINE_PUSH` | true | true=与原帖合并推送；false=先推原帖，再单独推 AI 分析 |

## 命令

| 命令 | 说明 |
|---|---|
| `/start` | 状态概览与命令列表 |
| `/keywords` | 关键词管理 |
| `/sources` | 订阅源开关与分类 |
| `/range` | 按时间范围查询历史帖 |
| `/archive` | 归档状态与手动触发 |
| `/aitest` | 测试 AI 接口连通性 |
| `/help` | 帮助 |

## 关键词规则

- 默认不区分大小写，支持正则
- 可按源限定：`关键词@源key`（如 `99刀@nodeseek`）
- 中文品牌可识别：`绿云`、`搬瓦工` 等中文品牌与 `hosthatch`、`racknerd` 等英文品牌同等对待，用于匹配本地行情历史。

## 目录结构

```
config.py      配置与默认提示词
main.py        入口与轮询主循环
monitor.py     RSS 拉取与关键词匹配
ai.py          AI 分析与输出清洗
storage.py     数据库读写
archive.py     归档搬运与范围查询
archive_cli.py 命令行范围查询
bot.py         Telegram 命令
webhook.py     企业微信 fan-out
migrate_split_db.py  旧库拆分迁移
scripts/       部署与备份脚本
tests/         单元测试
```

## 测试

```bash
python -m unittest discover -s tests -p 'test_*.py'
```

## 说明

- 单个 SQLite 库足够，持续累积靠归档控制体积
- 热库与归档库结构一致，查询时合并去重
- `.env` 与 `data/` 不随代码分发
