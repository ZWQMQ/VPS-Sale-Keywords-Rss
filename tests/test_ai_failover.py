import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import ai
import bot
import config
import storage


class FailoverTests(unittest.IsolatedAsyncioTestCase):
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

    def _event(self):
        event = storage.pending_ai_switch_event()
        return tuple(event[k] for k in ("previous", "current")) if event else None

    async def test_failover_and_recovery(self):
        calls = []

        async def invoke(post, history, provider):
            calls.append(provider)
            if provider == "primary" and calls.count("primary") == 1:
                raise ai.AIAnalysisError("HTTP 503：上游服务暂不可用")
            return "【概况】正常"

        with patch.object(ai, "is_enabled", return_value=True), \
             patch.object(ai, "backup_configured", return_value=True), \
             patch.object(ai, "_analyze_provider", side_effect=invoke):
            self.assertEqual(await ai.analyze({"title": "test"}), "【概况】正常")
            self.assertEqual(ai.active_provider(), "backup")
            self.assertEqual(self._event(), ("primary", "backup"))
            event = storage.pending_ai_switch_event()
            storage.mark_ai_switch_delivery(event["id"], "tg")
            storage.mark_ai_switch_delivery(event["id"], "hook")
            await ai.analyze({"title": "test"})
            self.assertTrue(await ai.check_primary_recovery())
            self.assertEqual(self._event(), ("backup", "primary"))
            self.assertEqual(calls, ["primary", "backup", "backup", "primary"])

    async def test_both_fail_keeps_primary(self):
        with patch.object(ai, "is_enabled", return_value=True), \
             patch.object(ai, "backup_configured", return_value=True), \
             patch.object(ai, "_analyze_provider", new=AsyncMock(side_effect=ai.AIAnalysisError("HTTP 401"))):
            with self.assertRaisesRegex(ai.AIAnalysisError, "主模型失败.*备用模型失败"):
                await ai.analyze({})
            self.assertEqual(ai.active_provider(), "primary")
            self.assertIsNone(self._event())

    async def test_no_backup_and_failed_recovery(self):
        with patch.object(ai, "is_enabled", return_value=True), \
             patch.object(ai, "backup_configured", return_value=False), \
             patch.object(ai, "_analyze_provider", new=AsyncMock(side_effect=ai.AIAnalysisError("超时"))):
            with self.assertRaisesRegex(ai.AIAnalysisError, "超时"):
                await ai.analyze({})
            ai._active_provider = "backup"
            self.assertFalse(await ai.check_primary_recovery())
            self.assertEqual(ai.active_provider(), "backup")
            self.assertIsNone(self._event())

    async def test_notice_to_both_channels(self):
        await ai._switch("backup", "HTTP 503")
        context = type("Ctx", (), {"bot": object()})()
        with patch.object(bot, "_send_with_retry", new=AsyncMock(return_value=True)) as tg, \
             patch.object(bot, "_forward_to_webhooks", new=AsyncMock(return_value=True)) as hook, \
             patch.object(bot.webhook, "is_configured", return_value=True):
            await bot.ai_switch_notifications(context)
            self.assertIn("主模型 → 备用模型", tg.await_args.args[2])
            self.assertIn("HTTP 503", hook.await_args.args[0])
            self.assertIsNone(self._event())


if __name__ == "__main__":
    unittest.main()
