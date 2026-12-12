import logging
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import bot
import config
import monitor
import rank
import storage
from telegram.error import RetryAfter


class DeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def run_overflow(self, tg_results, hook_results):
        posts = [dict(post_id=str(i), source='audit', title='audit ' + str(i) + 'x' * 1800,
                      link='https://example.com/' + str(i), category='', author='', summary='')
                 for i in range(4)]
        seen, records = [], []
        with ExitStack() as stack:
            def mock(obj, name, **kw):
                return stack.enter_context(patch.object(obj, name, **kw))
            mock(config, 'SOURCES', new=[dict(key='audit', name='audit', enabled=True, category_param=False)])
            mock(config, 'MAX_NOTIFICATIONS_PER_POLL', new=1)
            mock(storage, 'get_setting', side_effect=lambda k: 'true' if k in ('initialized', 'baseline:audit') else None)
            mock(storage, 'list_keywords', return_value=[dict(keyword='audit', enabled=True, source=None, category=None, match_mode='substring')])
            mock(storage, 'list_blacklist', return_value=[])
            mock(storage, 'upsert_feed_items')
            mock(storage, 'is_seen', return_value=False)
            mock(storage, 'mark_seen', side_effect=seen.append)
            mock(storage, 'log_notification', side_effect=lambda *a, **kw: records.append(a))
            mock(monitor, 'fetch_source', new=AsyncMock(return_value=posts))
            mock(bot.ai, 'is_enabled', return_value=False)
            mock(bot.webhook, 'is_configured', return_value=True)
            mock(bot, '_deliver_notification', new=AsyncMock(return_value=True))
            mock(bot, '_send_with_retry', new=AsyncMock(side_effect=tg_results))
            mock(bot, '_forward_to_webhooks', new=AsyncMock(side_effect=hook_results))
            mock(bot, '_push_retry', new={})
            mock(bot, '_flood_until', new=0)
            mock(bot.asyncio, 'sleep', new=AsyncMock())
            await bot._poll_once(SimpleNamespace(bot=None))
        return seen, {a[0]: a[8] for a in records}

    async def test_later_webhook_success_does_not_hide_failed_chunk(self):
        seen, statuses = await self.run_overflow([False, True, True], [False, False, True])
        self.assertNotIn('audit:1', seen)
        self.assertEqual(statuses['audit:1'], 'failed')
        self.assertEqual(statuses['audit:2'], 'sent')
        self.assertEqual(statuses['audit:3'], 'sent')

    async def test_successful_chunks_not_retried_when_later_chunk_fails(self):
        seen, statuses = await self.run_overflow([True, True, False], [False, False, False])
        self.assertIn('audit:1', seen)
        self.assertIn('audit:2', seen)
        self.assertNotIn('audit:3', seen)
        self.assertEqual(statuses['audit:3'], 'failed')

    async def test_webhook_can_deliver_a_chunk_when_telegram_fails(self):
        seen, statuses = await self.run_overflow([False] * 3, [True] * 3)
        self.assertEqual(len(seen), 4)
        self.assertTrue(all(status == 'sent' for status in statuses.values()))

    async def test_short_flood_is_bounded_for_send_and_reply(self):
        for kind in ('send', 'reply'):
            for wait in (1, 15):
                with self.subTest(kind=kind, wait=wait):
                    call = AsyncMock(side_effect=RetryAfter(wait))
                    with patch.object(bot.asyncio, 'sleep', new=AsyncMock()) as sleep, patch.object(bot, '_flood_until', 0):
                        if kind == 'send':
                            result = await bot._send_with_retry(SimpleNamespace(send_message=call), 1, 'test')
                            self.assertFalse(result)
                        else:
                            result = await bot._reply(SimpleNamespace(message=SimpleNamespace(reply_text=call)), 'test')
                            self.assertIsNone(result)
                        self.assertLessEqual(call.await_count, 4)
                        self.assertLessEqual(sum(c.args[0] for c in sleep.await_args_list), 30)
                        self.assertTrue(bot._flood_active())

    async def test_short_flood_can_recover(self):
        call = AsyncMock(side_effect=[RetryAfter(1), SimpleNamespace()])
        with patch.object(bot.asyncio, 'sleep', new=AsyncMock()):
            self.assertTrue(await bot._send_with_retry(SimpleNamespace(send_message=call), 1, 'test'))
        self.assertEqual(call.await_count, 2)


class RankTests(unittest.TestCase):
    def test_html_escaped_and_plain_text_preserved(self):
        item = dict(title='卖VPS <优惠> & 溢价500', premium=500, ratio=None,
                    link='https://example.com/?a=1&b=2')
        with patch.object(rank, 'collect', return_value=[item]):
            markup = rank.build_report()
            self.assertIn('&lt;优惠&gt; &amp;', markup)
            self.assertIn('?a=1&amp;b=2', markup)
            plain = rank.build_report_plain()
            self.assertIn(item['title'], plain)
            self.assertIn(item['link'], plain)
            self.assertNotIn('<b>', plain)
