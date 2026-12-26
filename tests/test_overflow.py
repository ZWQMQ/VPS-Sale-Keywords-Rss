"""企微正文按 UTF-8 字节切分与逐端点成功记账回归。"""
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


class OverflowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.old = (config.DATABASE_PATH, config.POSTS_DB_PATH)
        config.DATABASE_PATH = os.path.join(self.tmp.name, "cfg.db")
        config.POSTS_DB_PATH = os.path.join(self.tmp.name, "posts.db")
        storage.init_db()

    def tearDown(self):
        config.DATABASE_PATH, config.POSTS_DB_PATH = self.old
        self.tmp.cleanup()

    def test_split_preserves_full_unicode_text_with_byte_limit(self):
        text = "标题：" + "中" * 5000
        chunks = bot._split_utf8_bytes(text, 4000)
        self.assertGreater(len(chunks), 1)
        self.assertEqual("".join(chunks), text)
        self.assertTrue(all(len(chunk.encode("utf-8")) <= 4000 for chunk in chunks))

    async def test_wecom_target_marks_done_only_after_all_chunks(self):
        hook = {"name": "wx", "url": "https://wx", "type": "wecom"}
        sent = []

        async def fake_send(text, *, hooks=None):
            sent.append(text)
            return {"wx": len(sent) < 2}

        with mock.patch.object(bot, "_webhook_enabled", return_value=True), \
                mock.patch.object(bot, "_webhook_targets", return_value={"hook:x": hook}), \
                mock.patch.object(bot.webhook, "send_all", fake_send):
            ok = await bot._send_to_target(None, "hook:x", "html", "中" * 3000)

        self.assertFalse(ok)
        self.assertGreater(len(sent), 1)
        self.assertTrue(all(len(part.encode("utf-8")) <= 4000 for part in sent))

    async def test_overflow_persists_each_post_and_retries_missing_target(self):
        storage.add_keyword("kw")
        posts = [
            ("s:1", {"post_id": "1", "source": "s", "title": "first", "link": "l1",
                     "summary": "", "category": "", "author": ""}, ["kw"]),
            ("s:2", {"post_id": "2", "source": "s", "title": "second", "link": "l2",
                     "summary": "", "category": "", "author": ""}, ["kw"]),
        ]
        sent = []
        hook_ok = {"value": False}

        async def fake_send(ctx, target, html_text, plain_text):
            sent.append((target, plain_text))
            return "second" not in plain_text or target == "telegram" or hook_ok["value"]

        with mock.patch.object(bot.config, "MAX_NOTIFICATIONS_PER_POLL", 1), \
                mock.patch.object(bot.ai, "is_enabled", return_value=False), \
                mock.patch.object(bot, "_active_targets", return_value=["telegram", "hook:x"]), \
                mock.patch.object(bot, "_send_to_target", fake_send), \
                mock.patch.object(bot.asyncio, "sleep", new=mock.AsyncMock()):
            await bot._deliver_posts(None, posts)

        # overflow 已冻结并保留失败端点状态，成功端点只发送一次
        self.assertTrue(any("second" in text for _, text in sent))
        pending = storage.pending_push_messages(10 ** 12)
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["done"], ["telegram"])

        storage.defer_push_message("overflow:s:2", 0)
        sent.clear()
        hook_ok["value"] = True
        with mock.patch.object(bot, "_send_to_target", fake_send):
            await bot._resume_deliveries(None)
        self.assertEqual([target for target, _ in sent], ["hook:x"])
        self.assertEqual(storage.pending_push_messages(10 ** 12), [])


if __name__ == "__main__":
    unittest.main()
