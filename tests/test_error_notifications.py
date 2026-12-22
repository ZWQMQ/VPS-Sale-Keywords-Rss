"""回归：Telegram 轮询网络异常不应误报成命令执行失败。"""
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from telegram.error import NetworkError

import bot
import config


class _FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, **kwargs):
        self.sent.append(kwargs)


class _FakeMessage:
    def __init__(self):
        self.replies = []

    async def reply_text(self, text):
        self.replies.append(text)


class ErrorNotificationTest(unittest.IsolatedAsyncioTestCase):
    async def test_polling_network_error_is_not_reported_to_user(self):
        fake_bot = _FakeBot()
        context = SimpleNamespace(
            error=NetworkError("httpx.ConnectError: "),
            bot=fake_bot,
        )
        with mock.patch.object(bot.logger, "warning") as warn, \
                mock.patch.object(config, "ALLOWED_USER_ID", 123):
            await bot.on_error(None, context)

        self.assertEqual(fake_bot.sent, [])
        warn.assert_called_once()

    async def test_command_network_error_still_replies(self):
        message = _FakeMessage()
        update = SimpleNamespace(effective_message=message)
        context = SimpleNamespace(error=NetworkError("httpx.ConnectError: "), bot=None)
        with mock.patch.object(bot.logger, "error"):
            await bot.on_error(update, context)

        self.assertEqual(len(message.replies), 1)
        self.assertTrue(message.replies[0].startswith("⚠️ 命令执行失败："))

    async def test_non_network_background_error_still_notifies_admin(self):
        fake_bot = _FakeBot()
        context = SimpleNamespace(error=RuntimeError("boom"), bot=fake_bot)
        with mock.patch.object(bot.logger, "error"), \
                mock.patch.object(config, "ALLOWED_USER_ID", 123):
            await bot.on_error(None, context)

        self.assertEqual(len(fake_bot.sent), 1)
        self.assertEqual(fake_bot.sent[0]["chat_id"], 123)
        self.assertIn("命令执行失败", fake_bot.sent[0]["text"])


if __name__ == "__main__":
    unittest.main()
