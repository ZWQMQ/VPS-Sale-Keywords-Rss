import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import ai
import bot
import config
import storage


class Reliability(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = config.DATABASE_PATH
        config.DATABASE_PATH = os.path.join(self.tmp.name, "db")
        posts = patch.object(config, "POSTS_DB_PATH", os.path.join(self.tmp.name, "posts.db"))
        posts.start()
        self.addCleanup(posts.stop)
        storage.init_db()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(setattr, config, "DATABASE_PATH", self.old)
        ai._active_provider = "primary"

    async def test_backup_failure_tries_primary_and_records(self):
        ai._active_provider = "backup"

        async def call(post, history, provider):
            if provider == "backup":
                raise ai.AIAnalysisError("timeout")
            return "【概况】正常"

        with patch.object(ai, "is_enabled", return_value=True), \
             patch.object(ai, "_analyze_provider", side_effect=call):
            self.assertEqual(await ai.analyze({}), "【概况】正常")
            self.assertEqual(ai.active_provider(), "primary")
            self.assertEqual(storage.pending_ai_switch_event()["current"], "primary")

    async def test_switch_survives_outbox_write_failure(self):
        async def call(post, history, provider):
            if provider == "primary":
                raise ai.AIAnalysisError("HTTP 503")
            return "【概况】正常"

        with patch.object(ai, "is_enabled", return_value=True), \
             patch.object(ai, "backup_configured", return_value=True), \
             patch.object(ai, "_analyze_provider", side_effect=call), \
             patch.object(storage, "add_ai_switch_event", side_effect=RuntimeError("disk full")):
            self.assertEqual(await ai.analyze({}), "【概况】正常")
            self.assertEqual(ai.active_provider(), "backup")

    async def test_both_failed_retains_backup(self):
        ai._active_provider = "backup"
        with patch.object(ai, "is_enabled", return_value=True), \
             patch.object(ai, "_analyze_provider", new=AsyncMock(side_effect=ai.AIAnalysisError("timeout"))):
            with self.assertRaisesRegex(ai.AIAnalysisError, "备用模型失败.*主模型失败"):
                await ai.analyze({})
            self.assertEqual(ai.active_provider(), "backup")

    async def test_notice_retry_backoff_and_no_duplicate(self):
        await ai._switch("backup", "test")
        context = type("C", (), {"bot": object()})()
        now = [1000.0]
        tg = AsyncMock(return_value=True)
        hook = AsyncMock(side_effect=[False, True])
        with patch.object(bot, "_send_with_retry", tg), \
             patch.object(bot, "_forward_to_webhooks", hook), \
             patch.object(bot.webhook, "is_configured", return_value=True), \
             patch("bot.time.time", side_effect=lambda: now[0]):
            await bot.ai_switch_notifications(context)
            self.assertEqual(storage.pending_ai_switch_event()["hook_attempts"], 1)
            await bot.ai_switch_notifications(context)
            self.assertIsNotNone(storage.pending_ai_switch_event())
            now[0] = 1010.0
            await bot.ai_switch_notifications(context)
            self.assertIsNone(storage.pending_ai_switch_event())
            self.assertEqual(tg.await_count, 1)

    async def test_failed_telegram_does_not_block_next_event(self):
        await ai._switch("backup", "first")
        await ai._switch("primary", "second")
        context = type("C", (), {"bot": object()})()
        with patch.object(bot, "_send_with_retry", new=AsyncMock(return_value=False)), \
             patch.object(bot, "_forward_to_webhooks", new=AsyncMock(return_value=True)), \
             patch.object(bot.webhook, "is_configured", return_value=True):
            await bot.ai_switch_notifications(context)
        events = storage.pending_ai_switch_events(10)
        self.assertEqual(len(events), 2)
        self.assertTrue(all(e["hook_done"] == 1 for e in events))
        self.assertTrue(all(e["tg_attempts"] == 1 for e in events))

    async def test_aitest_rejects_bad_and_selects_backup(self):
        with patch.object(ai, "is_enabled", return_value=True), \
             patch.object(ai, "backup_configured", return_value=True), \
             patch.object(ai, "_analyze_provider", new=AsyncMock(side_effect=ai.AIAnalysisError("空响应"))) as call:
            ok, detail = await ai.test_connection("backup")
            self.assertFalse(ok)
            self.assertIn("空响应", detail)
            self.assertEqual(call.await_args.args[2], "backup")


if __name__ == "__main__":
    unittest.main()
