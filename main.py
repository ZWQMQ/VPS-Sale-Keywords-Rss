"""RSShub 入口：装配 storage、Telegram Application、轮询任务。"""
import logging
import asyncio
import monitor
import health

from telegram.ext import Application, CommandHandler

import archive
import bot
import config
import rank
import digest
import storage


def _setup_logging() -> None:
    logging.basicConfig(
        format="%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        level=logging.INFO,
    )
    for name in ("httpx", "httpcore", "apscheduler"):
        logging.getLogger(name).setLevel(logging.WARNING)


async def shutdown(app):
    tasks = list(bot._source_fetch_tasks.values())
    bot._source_fetch_tasks.clear()
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await monitor.close_session()


def main() -> None:
    _setup_logging()
    log = logging.getLogger(__name__)

    config.validate()
    health.start()
    storage.init_db()
    backfilled = storage.backfill_feed_items_from_notifications()
    retention = archive.parse_retention(config.ARCHIVE_RETENTION)
    log.info("配置库: %s", config.DATABASE_PATH)
    log.info("帖子库: %s（历史推送补入 %d 条）", config.POSTS_DB_PATH, backfilled)
    log.info(
        "归档: %s，热库存 %d 天，保留 %s",
        config.ARCHIVE_DIR if config.ARCHIVE_ENABLED else "关闭",
        config.FEED_HOT_KEEP_DAYS,
        "永久" if retention.forever else config.ARCHIVE_RETENTION,
    )
    log.info("订阅源: %s", ", ".join(f"{s['key']}({s['name']})" for s in config.SOURCES))
    log.info("AI 分析: %s", "开启 (" + config.AI_MODEL + ")" if config.AI_ENABLED else "关闭")

    app = (
        Application.builder()
        .post_shutdown(shutdown)
        .token(config.TELEGRAM_BOT_TOKEN)
        .connect_timeout(15)
        .read_timeout(30)
        .write_timeout(30)
        .pool_timeout(10)
        .get_updates_connect_timeout(15)
        .get_updates_read_timeout(30)
        .build()
    )

    app.add_handler(CommandHandler(["start", "help"], bot.cmd_start))
    app.add_handler(CommandHandler("add", bot.cmd_add))
    app.add_handler(CommandHandler("remove", bot.cmd_remove))
    app.add_handler(CommandHandler("list", bot.cmd_list))
    app.add_handler(CommandHandler("block", bot.cmd_block))
    app.add_handler(CommandHandler("unblock", bot.cmd_unblock))
    app.add_handler(CommandHandler("blocks", bot.cmd_blocks))
    app.add_handler(CommandHandler("sources", bot.cmd_sources))
    app.add_handler(CommandHandler("status", bot.cmd_status))
    app.add_handler(CommandHandler("pause", bot.cmd_pause))
    app.add_handler(CommandHandler("resume", bot.cmd_resume))
    app.add_handler(CommandHandler("history", bot.cmd_history))
    app.add_handler(CommandHandler("range", bot.cmd_range))
    app.add_handler(CommandHandler("testhook", bot.cmd_testhook))
    app.add_handler(CommandHandler(["push", "tg", "webhook"], bot.cmd_push))
    app.add_handler(CommandHandler("ai", bot.cmd_ai))
    app.add_handler(CommandHandler("combine", bot.cmd_combine))
    app.add_handler(CommandHandler("aitest", bot.cmd_aitest))
    app.add_handler(CommandHandler("analyze", bot.cmd_analyze))
    app.add_handler(CommandHandler("rank", rank.cmd_rank))
    app.add_handler(CommandHandler(["digest", "disgest"], bot.cmd_digest))
    app.add_error_handler(bot.on_error)

    app.job_queue.run_repeating(
        bot.poll_rss,
        interval=config.POLL_INTERVAL,
        first=5,
        name="rss_poll",
    )
    # 通知队列快速排空；仅使用备用时每 5 分钟检查主模型。
    app.job_queue.run_repeating(bot.ai_switch_notifications, interval=5, first=5, name="ai_switch_notifications")
    app.job_queue.run_repeating(bot.ai_recovery_check, interval=config.AI_HEALTH_INTERVAL, first=config.AI_HEALTH_INTERVAL, name="ai_recovery_check")
    # 补发：半途失败或重启遗留的待发送消息，按端点补齐
    app.job_queue.run_repeating(bot._resume_deliveries, interval=30, first=25, name="resume_deliveries")

    # 溢价榜：每 60 秒看一眼是否到点，到点才发
    app.job_queue.run_repeating(rank.tick, interval=60, first=20, name="rank_tick")
    app.job_queue.run_repeating(digest.tick, interval=60, first=30, name="digest_tick")
    app.job_queue.run_repeating(health.check_resources, interval=300, first=90, name='resource_watch')

    log.info("Bot 启动 — user_id=%d  间隔=%ds", config.ALLOWED_USER_ID, config.POLL_INTERVAL)
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
