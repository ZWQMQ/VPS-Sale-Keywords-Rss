"""Webhook result identity must survive duplicate display names."""
import unittest
from unittest.mock import AsyncMock, patch

import config
import webhook


class Session:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass


class WebhookReviewTests(unittest.IsolatedAsyncioTestCase):
    async def test_duplicate_names_preserve_each_delivery_result(self):
        hooks = [{"name": "dup", "url": "https://a.invalid"}, {"name": "dup", "url": "https://b.invalid"}, {"name": "dup (2)", "url": "https://c.invalid"}]
        with patch.object(config, "WEBHOOKS", hooks), patch.object(webhook.aiohttp, "ClientSession", return_value=Session()), patch.object(webhook, "_post_one", new=AsyncMock(side_effect=[True, False, True])) as post:
            results = await webhook.send_all("mock")
        self.assertEqual(results, {"dup": True, "dup (3)": False, "dup (2)": True})
        self.assertTrue(any(results.values()))
        self.assertEqual(post.await_count, 3)
        self.assertEqual(hooks[1]["name"], "dup")

    async def test_session_failure_preserves_all_endpoint_identities(self):
        hooks = [{"name": "dup", "url": "https://a.invalid"}, {"name": "dup", "url": "https://b.invalid"}]
        with patch.object(config, "WEBHOOKS", hooks), patch.object(webhook.aiohttp, "ClientSession", side_effect=RuntimeError("mock failure")):
            self.assertEqual(await webhook.send_all("mock"), {"dup": False, "dup (2)": False})

    def test_config_names_are_unique_across_wecom_and_generic_hooks(self):
        hooks = config._parse_wecom_urls("https://a.invalid") + config._parse_webhook_urls('[{"name":"企业微信-1","url":"https://b.invalid"},{"name":"企业微信-1 (2)","url":"https://c.invalid"}]')
        unique = config._unique_webhook_names(hooks)
        self.assertEqual([h["name"] for h in unique], ["企业微信-1", "企业微信-1 (3)", "企业微信-1 (2)"])
        self.assertEqual([h["url"] for h in unique], [h["url"] for h in hooks])
