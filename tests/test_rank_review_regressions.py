import json
import unittest
from contextlib import ExitStack
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import bot
import config
import rank
import storage
import webhook


class RankWindowTests(unittest.TestCase):
    def test_top_premium_after_first_3000_is_ranked(self):
        rows = [dict(title='溢价10', sent_at=datetime.utcnow().isoformat()) for _ in range(3000)]
        rows.append(dict(title='溢价99999', sent_at=datetime.utcnow().isoformat()))
        with patch.object(storage, 'notifications_since', return_value=rows), patch.object(config, 'RANK_MIN_PREMIUM', 1):
            self.assertEqual(rank.collect(top_n=1, days=7)[0]['premium'], 99999)


class RankDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_failed_channel_retries_without_resending_success(self):
        settings = {}
        with ExitStack() as stack:
            stack.enter_context(patch.object(rank, 'is_enabled', return_value=True))
            stack.enter_context(patch.object(rank, '_due', return_value=True))
            stack.enter_context(patch.object(rank, 'build_report', return_value='<b>report</b>'))
            stack.enter_context(patch.object(storage, 'get_setting', side_effect=settings.get))
            stack.enter_context(patch.object(storage, 'set_setting', side_effect=lambda k, v: settings.__setitem__(k, v)))
            stack.enter_context(patch.object(bot, '_telegram_enabled', return_value=True))
            stack.enter_context(patch.object(bot, '_webhook_enabled', return_value=True))
            stack.enter_context(patch.object(webhook, 'is_configured', return_value=True))
            tg = stack.enter_context(patch.object(bot, '_send_with_retry', new=AsyncMock(return_value=True)))
            hook = stack.enter_context(patch.object(bot, '_forward_to_webhooks', new=AsyncMock(side_effect=[False, True])))
            await rank.tick(SimpleNamespace(bot=None))
            self.assertNotIn('rank:last_daily', settings)
            self.assertTrue(json.loads(settings['rank:pending'])['tg_done'])
            await rank.tick(SimpleNamespace(bot=None))
            self.assertEqual(tg.await_count, 1)
            self.assertEqual(hook.await_count, 2)
            self.assertEqual(settings['rank:pending'], '')
            self.assertIn('rank:last_daily', settings)

    async def test_pending_delivery_honors_channel_switch(self):
        settings = {'rank:pending': json.dumps(dict(at=datetime.now(rank._TZ).isoformat(),
                    text='<b>saved report</b>', tg_done=True, hook_done=False))}
        with patch.object(rank, 'is_enabled', return_value=True), \
             patch.object(storage, 'get_setting', side_effect=settings.get), \
             patch.object(storage, 'set_setting', side_effect=lambda k, v: settings.__setitem__(k, v)), \
             patch.object(bot, '_telegram_enabled', return_value=True), \
             patch.object(bot, '_webhook_enabled', return_value=False), \
             patch.object(bot, '_send_with_retry', new=AsyncMock()) as tg, \
             patch.object(bot, '_forward_to_webhooks', new=AsyncMock()) as hook:
            await rank.tick(SimpleNamespace(bot=None))
            tg.assert_not_awaited()
            hook.assert_not_awaited()
            self.assertEqual(settings['rank:pending'], '')


if __name__ == '__main__':
    unittest.main()
