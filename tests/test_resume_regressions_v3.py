"""回归：补发不得整帖重发、补发任务互斥、补发重试封顶。"""
import asyncio
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bot  # noqa: E402
import config  # noqa: E402
import storage  # noqa: E402


class ResumeRegressionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._old = (config.DATABASE_PATH, config.POSTS_DB_PATH)
        config.DATABASE_PATH = os.path.join(self.tmp.name, "cfg.db")
        config.POSTS_DB_PATH = os.path.join(self.tmp.name, "posts.db")
        storage.init_db()
        bot._delivery_pending.clear()
        bot._delivery_active.clear()
        bot._resume_busy = False
        bot._poll_busy = False

    def tearDown(self):
        config.DATABASE_PATH, config.POSTS_DB_PATH = self._old
        self.tmp.cleanup()

    def _post(self):
        return dict(post_id="1", source="s", title="t", link="l", summary="",
                    category="", author="", source_name="s")

    async def test_resume_completes_missing_target_without_resending_all(self):
        post = self._post()
        storage.enqueue_delivery("s:1", post, ["kw"])
        sent = []
        state = {"hook": False}

        async def fake_send(ctx, target, html_text, plain_text):
            sent.append(target)
            return True if target == "telegram" else state["hook"]

        with mock.patch.object(bot, "_active_targets", return_value=["telegram", "hook:x"]), \
                mock.patch.object(bot, "_send_to_target", fake_send), \
                mock.patch.object(bot.ai, "is_enabled", return_value=False), \
                mock.patch.object(bot, "_start_delivery_worker"), \
                mock.patch.object(bot.asyncio, "sleep", new=mock.AsyncMock()):
            await bot._deliver_posts(None, [("s:1", post, ["kw"])])
            self.assertEqual(sent, ["telegram", "hook:x"])
            self.assertEqual(sent.count("telegram"), 1)

            sent.clear()
            state["hook"] = True
            await bot._resume_deliveries(None)
            # 只补之前缺少的端点
            self.assertEqual(sent, ["hook:x"])
            self.assertIn("s:1", bot._delivery_pending)

            sent.clear()
            await bot._drain_deliveries(None)
            # worker 收尾时不得再发一遍
            self.assertEqual(sent, [])
            self.assertTrue(storage.is_seen("s:1"))
            self.assertEqual(storage.pending_deliveries(), [])
            self.assertIsNone(storage.get_push_message("post:s:1"))

    async def test_resume_gives_up_after_attempt_cap(self):
        storage.enqueue_delivery("s:1", self._post(), ["kw"])
        storage.ensure_push_message("post:s:1", "h", "p", ["telegram"])
        for _ in range(10):
            storage.defer_push_message("post:s:1", 0)
        sent = []

        async def fail(ctx, target, html_text, plain_text):
            sent.append(target)
            return False

        with mock.patch.object(bot, "_active_targets", return_value=["telegram"]), \
                mock.patch.object(bot, "_send_to_target", fail):
            await bot._resume_deliveries(None)

        self.assertEqual(sent, [])
        self.assertIsNone(storage.get_push_message("post:s:1"))
        self.assertTrue(storage.is_seen("s:1"))
        self.assertEqual(storage.pending_deliveries(), [])

    async def test_concurrent_resume_only_sends_once(self):
        storage.ensure_push_message("ai:s:1", "h", "p", ["telegram"])
        sent = []

        async def slow_send(ctx, target, html_text, plain_text):
            sent.append(target)
            await asyncio.sleep(0)
            return True

        with mock.patch.object(bot, "_active_targets", return_value=["telegram"]), \
                mock.patch.object(bot, "_send_to_target", slow_send):
            await asyncio.gather(
                bot._resume_deliveries(None),
                bot._resume_deliveries(None),
            )

        self.assertEqual(sent, ["telegram"])
        self.assertIsNone(storage.get_push_message("ai:s:1"))


if __name__ == "__main__":
    unittest.main()
