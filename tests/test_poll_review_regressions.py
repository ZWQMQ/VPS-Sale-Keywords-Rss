import asyncio
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import bot
import config
import storage


class PollReviewTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.tasks = []
        self.settings = {'initialized': 'true', 'baseline:fast': 'true', 'baseline:slow': 'true'}
        self.seen = set()
        self.sources = [dict(key=k, name=k, enabled=True, category_param=False) for k in ('slow', 'fast')]
        for name, value in {'_source_fetch_tasks': {}, '_delivery_task': None,
                            '_delivery_pending': {}, '_delivery_active': set(), '_push_retry': {},
                            '_rss_fail_count': {}, '_alerted_sources': {}}.items():
            self.stack.enter_context(patch.object(bot, name, value))
        self.stack.enter_context(patch.object(config, 'SOURCES', self.sources))
        self.stack.enter_context(patch.object(storage, 'get_setting', side_effect=self.settings.get))
        self.stack.enter_context(patch.object(storage, 'set_setting', side_effect=self.settings.__setitem__))
        self.stack.enter_context(patch.object(storage, 'list_keywords', return_value=[
            dict(keyword='sale', enabled=True, source=None, category=None, match_mode='substring')]))
        self.stack.enter_context(patch.object(storage, 'list_blacklist', return_value=[]))
        self.stack.enter_context(patch.object(storage, 'is_seen', side_effect=self.seen.__contains__))
        self.stack.enter_context(patch.object(storage, 'mark_seen', side_effect=self.seen.add))
        self.stack.enter_context(patch.object(storage, 'mark_many_seen', side_effect=self.seen.update))
        self.stack.enter_context(patch.object(storage, 'upsert_feed_items'))
        self.stack.enter_context(patch.object(storage, 'log_notification'))
        self.context = SimpleNamespace(bot=None, application=SimpleNamespace(create_task=self.create_task))

    def create_task(self, coro):
        task = asyncio.create_task(coro)
        self.tasks.append(task)
        return task

    async def asyncTearDown(self):
        tasks = self.tasks + list(bot._source_fetch_tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def post(self, source, number='1'):
        return dict(post_id=number, source=source, title='sale VPS', link='https://example.com/' + number,
                    category='', author='', summary='')

    async def test_slow_source_does_not_block_fast_source_and_is_not_restarted(self):
        release = asyncio.Event()
        calls = []
        async def fetch(src, keywords):
            calls.append(src['key'])
            if src['key'] == 'slow':
                await release.wait()
                return [self.post('slow')]
            return [self.post('fast')]
        async def delivered(context, items):
            self.seen.update(item[0] for item in items)
        with patch.object(bot, '_fetch_source_entries', side_effect=fetch), \
             patch.object(bot, '_deliver_posts', side_effect=delivered):
            await asyncio.wait_for(bot._poll_once(self.context, background_delivery=True), 1)
            await asyncio.gather(*self.tasks)
            self.assertIn('fast:1', self.seen)
            self.assertNotIn('slow:1', self.seen)
            await bot._poll_once(self.context, background_delivery=True)
            self.assertEqual(calls.count('slow'), 1)
            release.set()
            await asyncio.gather(*bot._source_fetch_tasks.values())
            await bot._poll_once(self.context, background_delivery=True)
            await asyncio.gather(*self.tasks)
            self.assertIn('slow:1', self.seen)

    async def test_busy_delivery_does_not_block_fetch_or_duplicate_active_post(self):
        release = asyncio.Event()
        async def deliver(context, items):
            await release.wait()
            self.seen.update(item[0] for item in items)
        with patch.object(bot, '_fetch_source_entries', new=AsyncMock(return_value=[self.post('fast')])), \
             patch.object(bot, '_deliver_posts', side_effect=deliver) as delivery:
            await bot._poll_once(self.context, background_delivery=True)
            await asyncio.wait_for(bot._poll_once(self.context, background_delivery=True), 1)
            self.assertEqual(delivery.await_count, 1)
            self.assertFalse(bot._delivery_pending)
            release.set()
            await asyncio.gather(*self.tasks)

    async def test_failed_delivery_retained_after_post_leaves_feed(self):
        bot._delivery_pending['fast:1'] = ('fast:1', self.post('fast'), ['sale'])
        with patch.object(bot, '_deliver_posts', new=AsyncMock()) as deliver:
            await bot._drain_deliveries(self.context)
            self.assertIn('fast:1', bot._delivery_pending)
            self.assertEqual(deliver.await_count, 1)
        async def success(context, items):
            self.seen.update(item[0] for item in items)
        with patch.object(bot, '_fetch_source_entries', new=AsyncMock(return_value=[])), \
             patch.object(bot, '_deliver_posts', side_effect=success):
            await bot._poll_once(self.context, background_delivery=True)
            await asyncio.gather(*self.tasks)
        self.assertIn('fast:1', self.seen)
        self.assertFalse(bot._delivery_pending)

    async def test_cancelled_delivery_returns_unseen_items_to_queue(self):
        bot._delivery_pending['fast:1'] = ('fast:1', self.post('fast'), ['sale'])
        started = asyncio.Event()
        async def deliver(context, items):
            started.set()
            await asyncio.Event().wait()
        with patch.object(bot, '_deliver_posts', side_effect=deliver):
            task = self.create_task(bot._drain_deliveries(self.context))
            await started.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertIn('fast:1', bot._delivery_pending)
        self.assertFalse(bot._delivery_active)

    async def test_idle_poll_cleans_existing_fetch_tasks(self):
        for no_sources in (True, False):
            task = asyncio.create_task(asyncio.Event().wait())
            bot._source_fetch_tasks['fast'] = task
            with patch.object(config, 'SOURCES', [] if no_sources else self.sources), \
                 patch.object(storage, 'list_keywords', return_value=[]):
                await bot._poll_once(self.context, background_delivery=True)
            self.assertTrue(task.cancelled())
            self.assertFalse(bot._source_fetch_tasks)

    async def test_first_baseline_initializes_before_following_new_post(self):
        self.settings.clear()
        with patch.object(config, 'SOURCES', [self.sources[1]]), \
             patch.object(bot, '_fetch_source_entries', new=AsyncMock(side_effect=[
                 [self.post('fast')], [self.post('fast', '2')]])), \
             patch.object(bot, '_deliver_posts', new=AsyncMock()) as deliver:
            await bot._poll_once(self.context)
            self.assertEqual(self.settings['initialized'], 'true')
            await bot._poll_once(self.context)
            self.assertEqual(deliver.await_args.args[1][0][0], 'fast:2')

    async def test_overflow_respects_disabled_telegram_and_both_disabled(self):
        items = [('fast:1', self.post('fast'), ['sale'])]
        with patch.object(config, 'MAX_NOTIFICATIONS_PER_POLL', 0), \
             patch.object(bot.ai, 'is_enabled', return_value=False), \
             patch.object(bot, '_telegram_enabled', return_value=False), \
             patch.object(bot, '_webhook_enabled', return_value=True), \
             patch.object(bot.webhook, 'is_configured', return_value=True), \
             patch.object(bot, '_send_with_retry', new=AsyncMock()) as tg, \
             patch.object(bot, '_forward_to_webhooks', new=AsyncMock(return_value=True)) as hook:
            await bot._deliver_posts(self.context, items)
            tg.assert_not_awaited()
            hook.assert_awaited_once()
            self.assertIn('fast:1', self.seen)
            self.seen.clear()
            with patch.object(bot, '_webhook_enabled', return_value=False):
                await bot._deliver_posts(self.context, items)
            self.assertEqual(hook.await_count, 1)
            self.assertIn('fast:1', self.seen)


if __name__ == '__main__':
    unittest.main()
