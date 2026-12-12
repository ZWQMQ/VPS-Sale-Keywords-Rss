import unittest
from unittest.mock import patch

import bot


class PushSwitchTests(unittest.TestCase):
    def setUp(self):
        self.settings = {}

    def _get(self, key):
        return self.settings.get(key)

    def test_default_enabled(self):
        with patch.object(bot.storage, "get_setting", side_effect=self._get):
            self.assertTrue(bot._telegram_enabled())
            self.assertTrue(bot._webhook_enabled())

    def test_explicit_false_disables(self):
        self.settings["push_telegram"] = "false"
        self.settings["push_webhook"] = "false"
        with patch.object(bot.storage, "get_setting", side_effect=self._get):
            self.assertFalse(bot._telegram_enabled())
            self.assertFalse(bot._webhook_enabled())

    def test_explicit_true_enables(self):
        self.settings["push_telegram"] = "true"
        with patch.object(bot.storage, "get_setting", side_effect=self._get):
            self.assertTrue(bot._telegram_enabled())


class ForwardGateTests(unittest.IsolatedAsyncioTestCase):
    async def test_forward_skipped_when_disabled(self):
        with patch.object(bot.storage, "get_setting", return_value="false"):
            self.assertFalse(await bot._forward_to_webhooks("x"))


if __name__ == "__main__":
    unittest.main()
