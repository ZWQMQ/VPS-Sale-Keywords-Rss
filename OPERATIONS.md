# RSSHUB 运行维护

使用 Python 3.12。修改直接依赖后同步更新 requirements.lock 中各平台发行包的 SHA256，构建时使用 --require-hashes。运行 `docker compose config -q` 校验配置，避免将密钥写入终端记录。CI 在 dev 的提交及目标为 dev 的拉取请求上执行。

## 订阅源与投递

管理员发送 `/combine` 查询，`/combine on` 等待 AI 分析后一并推送，`/combine off` 先推原帖再追加分析。设置保存在配置库中，优先于环境变量 AI_COMBINE_PUSH，已入队的帖子保留原方式。该开关不改变 AI 是否启用。超出平台长度限制时 Telegram 会缩短摘要，企业微信会分片。

`RSS_TIMEOUT` 默认 30 秒，允许 2 至 180 秒。订阅源独立拉取，共用连接池。`/sources` 显示本进程内最近成功、失败和连续失败次数。多个分类参数使用 `category_slugs`，例如 `{"trade":"sales"}`。映射不完整会报错。无有效 ID 的整批条目及损坏的订阅源计入拉取失败。汇总首发按字节分段，仅补发缺少的行和目标。外部接口已接收但未返回确认时，重试仍可能重复。

## 健康与告警

`docker inspect rsshub --format '{{.State.Health.Status}}'` 检查轮询心跳和两个数据库的可读性。单源失败沿用连续失败告警。`docker exec rsshub cat /tmp/rsshub-poll.json` 显示当前状态。每 5 分钟检查磁盘、inode、内存、Swap、端点连续失败和备份新鲜度，状态变化时走已有通知渠道。容器退出时依赖宿主监控。健康检查本身不会重启容器。

## SQLite

每天执行 `docker exec rsshub python backup_sqlite.py`，再执行 `docker exec rsshub python backup_sqlite.py --verify`。默认在 data/backups 保留 7 天，预留 100 MiB，可设置 BACKUP_RETENTION_DAYS 和 BACKUP_MIN_FREE_MB。两库各自在线快照，跨库不保证同一瞬间。演练在临时目录执行。恢复时停服，保留现有库和 WAL，选择同一时间戳的完整备份，在空数据目录中按 DATABASE_PATH 和 POSTS_DB_PATH 恢复并校验权限后启动。月归档和环境密钥应单独保护。异地目录需事先挂载，再将 `--offsite-dir /mnt/backup/rsshub` 加到备份命令，远端保留策略由存储端设置。
