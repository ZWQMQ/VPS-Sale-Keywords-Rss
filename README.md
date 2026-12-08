# VPS-Sale-Keywords-Rss

多源 RSS 关键词监控 + AI 行情分析工具。 VPS / 主机交易帖，命中关键词后推送 Telegram，可选企业微信 webhook。

## 监控源

| 源 | 说明 |
|---|---|
| NodeSeek | `rss.nodeseek.com`（只取交易区，条目级过滤） |
| SB.SB | `/go/trade/atom.xml` |
| V2EX | `二手交易` 节点 feed |
| LowEndTalk | `Service Transfers` 分区 |
| NodeLoc | `n/trade` 节点 |

所有源统一锁定交易分区，非交易条目直接丢弃。

## 功能

- 关键词过滤（支持按源限定、正则模式、不区分大小写）
- 黑名单：命中即跳过，可按源限定，优先于关键词匹配
- AI 两段分析：概况 / 行情
  - 行情优先在 NodeSeek 站内搜索同款，其次 LowEndTalk，再回退本地历史库
  - 标题加价（`+200`、`溢价200`）识别为溢价而不是售价
  - 汇率只用于换算，不写进输出
  - 节日/促销名（黑五、Cyber Monday、双11 等）可作为购买日期，用于推算到期日与剩余价值；非本帖明写的日期标注“按节日推算”
- 结构化行情历史：`feed_items` 保存标题与摘要，供后续比价
- 推送失败重试、单轮条数上限、溢出汇总
- 每源独立基线，新增源不会补推历史帖

## 快速开始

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

## 关键配置

| 变量 | 默认 | 说明 |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | - | 必填，BotFather 获取 |
| `ALLOWED_USER_ID` | - | 必填，你的 Telegram 数字 ID，只有它能用命令 |
| `AI_BASE_URL` | - | OpenAI 兼容接口地址 |
| `AI_API_KEY` | - | 接口密钥 |
| `POLL_INTERVAL` | 30 | 轮询间隔（秒） |
| `AI_MODEL` | - | 模型名，如 `gpt-4o-mini` |
| `AI_MAX_TOKENS` | 8000 | 输出上限；推理型模型给少了会空输出 |
| `AI_WEB_SEARCH` | true | 是否让模型联网搜索 |
| `AI_MAX_BYTES` | 1250 | AI 正文上限（企业微信 2048 字节约束） |
| `MAX_NOTIFICATIONS_PER_POLL` | 10 | 单轮最多推几条，超出走汇总 |
| `SEEN_KEEP_DAYS` | 180 | 已见记录保留天数，需大于源 feed 窗口 |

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
/sources              订阅源详情
/testhook             测试 webhook 连通性

【AI】
/ai                   查看 AI 配置
/aitest               测试模型连通性
/analyze <标题>       手工试分析一条
```

## 匹配规则

- **黑名单优先**：帖子先过黑名单，命中就标记已见、直接跳过，不参与关键词匹配。
- **链接不计入**：正文里的 URL 会先剔除，链接里的字符不会触发关键词。
- **短词要词边界**：`rn`、`ccs`、`cdt` 这类不超过 3 个字母的英文关键词必须独立成词，不会命中 `torna**rn**o`、`beauha**rn**ois` 里的片段。
- **4 位品牌词按包含匹配**：`halo`、`wawo` 这类 4 位品牌词不加词边界，因此 `halocloud`、`wawo59` 能命中；`greencloud` 等更长品牌词同样按包含匹配。
- **中文品牌可识别**：`绿云`、`搬瓦工` 等中文品牌与 `hosthatch`、`racknerd` 等英文品牌同等对待，用于匹配本地行情历史。


## 目录

```
main.py     入口与调度
bot.py      命令处理、轮询、推送
monitor.py  feed 拉取与匹配
ai.py       AI 分析与输出清洗
storage.py  SQLite 存储
webhook.py  企业微信/通用 webhook 转发
```

