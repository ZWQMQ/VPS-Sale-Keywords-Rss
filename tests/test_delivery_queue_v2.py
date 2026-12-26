"""回归：按端点投递、跨重启补发、AI 失败入队（对应 2026-12 审查）。"""
import asyncio
import os
import sys
import tempfile
import unittest
from datetime import datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai  # noqa: E402
import bot  # noqa: E402
import config  # noqa: E402
import storage  # noqa: E402


class _Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._env = (
            config.DATABASE_PATH,
            config.POSTS_DB_PATH,
        )
        config.DATABASE_PATH = os.path.join(self._tmp.name, "cfg.db")
        config.POSTS_DB_PATH = os.path.join(self._tmp.name, "posts.db")
        storage.init_db()

    def tearDown(self):
        config.DATABASE_PATH, config.POSTS_DB_PATH = self._env
        self._tmp.cleanup()


class PriceFieldTest(unittest.TestCase):
    def test_renewal_price_is_not_sale_price(self):
        text = "【概况】售价：700元；续费价格：365元；剩余价值：200元"
        fixed = ai._fix_sale_price_from_title(text, "100 出机器")
        self.assertIn("续费价格：365元", fixed)
        self.assertIn("售价：100元", fixed)

    def test_currency_suffix_title_keeps_price(self):
        text = "【概况】售价：700元；续费价格：365元；剩余价值：200元"
        fixed = ai._fix_sale_price_from_title(text, "100 HKD 出机器")
        self.assertEqual(fixed, text)


class DeliverMessageTest(_Base):
    async def test_partial_failure_is_not_success(self):
        sent = []

        async def fake_send(context, target, html_text, plain_text):
            sent.append(target)
            return target == "telegram"

        with mock.patch.object(bot, "_active_targets", return_value=["telegram", "hook:x"]), \
                mock.patch.object(bot, "_send_to_target", fake_send):
            complete, remaining = await bot._deliver_message(None, "post:k", "html", "plain")

        self.assertFalse(complete)
        self.assertEqual(remaining, ["hook:x"])
        self.assertEqual(sent, ["telegram", "hook:x"])

    async def test_retry_only_sends_missing_target(self):
        sent = []
        state = {"hook_ok": False}

        async def fake_send(context, target, html_text, plain_text):
            sent.append(target)
            if target == "telegram":
                return True
            return state["hook_ok"]

        with mock.patch.object(bot, "_active_targets", return_value=["telegram", "hook:x"]), \
                mock.patch.object(bot, "_send_to_target", fake_send):
            await bot._deliver_message(None, "post:k", "html", "plain")

        sent.clear()
        state["hook_ok"] = True
        with mock.patch.object(bot, "_active_targets", return_value=["telegram", "hook:x"]), \
                mock.patch.object(bot, "_send_to_target", fake_send):
            complete, remaining = await bot._deliver_message(None, "post:k", "html", "plain")

        # telegram 已记完成，重启后不会再发
        self.assertEqual(sent, ["hook:x"])
        self.assertTrue(complete)
        self.assertEqual(remaining, [])


class DeliveryQueueTest(_Base):
    def setUp(self):
        super().setUp()
        # 历史补发夹具需要存在活动关键词，否则恢复逻辑会按已删除规则清理队列。
        storage.add_keyword("kw1")

    def test_queue_survives_and_clears(self):
        storage.enqueue_delivery("s:1", {"title": "t"}, ["kw1"])
        storage.enqueue_delivery("s:1", {"title": "t"}, ["kw1"])
        pending = storage.pending_deliveries()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["post"]["title"], "t")
        self.assertEqual(pending[0]["keywords"], ["kw1"])
        storage.remove_delivery("s:1")
        self.assertEqual(storage.pending_deliveries(), [])

    async def test_ai_failure_is_queued_and_resumed(self):
        config.POSTS_DB_PATH = config.POSTS_DB_PATH
        storage.enqueue_delivery("s:1", {"title": "t"}, ["kw1"])
        post = {"title": "t", "link": "l", "source": "s", "post_id": "1"}

        async def fail(context, target, html_text, plain_text):
            return False

        with mock.patch.object(bot, "_active_targets", return_value=["telegram"]), \
                mock.patch.object(bot, "_send_to_target", fail):
            complete, _ = await bot._deliver_ai_notification(None, post, "AI 文本", post_key="s:1")
        self.assertFalse(complete)
        storage.defer_push_message("ai:s:1", 0)
        self.assertEqual(len(storage.pending_push_messages(10 ** 12)), 1)

        marked = []
        ok = mock.patch.object(storage, "mark_notifications_ai", lambda k: marked.append(k))
        with mock.patch.object(bot, "_active_targets", return_value=["telegram"]), \
                mock.patch.object(bot, "_send_to_target", lambda *a: _true()), ok:
            with mock.patch.object(bot, "_delivery_pending", {}):
                await bot._resume_deliveries(None)

        self.assertEqual(marked, ["s:1"])
        self.assertEqual(storage.pending_deliveries(), [])
        self.assertIsNone(storage.get_push_message("ai:s:1"))


class WebhookTargetingTest(unittest.IsolatedAsyncioTestCase):
    async def test_send_all_only_hits_given_hooks(self):
        import webhook

        seen = []

        async def fake_post_one(session, hook, text):
            seen.append(hook["name"])
            return True

        hooks = [{"name": "a", "url": "https://a"}, {"name": "b", "url": "https://b"}]
        with mock.patch.object(webhook, "_post_one", fake_post_one), \
                mock.patch.object(config, "_unique_webhook_names", lambda hs: list(hs)):
            result = await webhook.send_all("x", hooks=[hooks[1]])

        self.assertEqual(seen, ["b"])
        self.assertEqual(result, {"b": True})


async def _true():
    return True


if __name__ == "__main__":
    unittest.main()
