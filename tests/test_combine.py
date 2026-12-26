import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import bot
import config
import storage


class CombineTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.multiple(config, ALLOWED_USER_ID=42, AI_COMBINE_PUSH=False,
                                        DATABASE_PATH=tmp.name+'/cfg', POSTS_DB_PATH=tmp.name+'/posts'))
        storage.init_db()
        storage.add_keyword('kw')
        self.reply = self.enterContext(patch.object(bot, '_reply', new_callable=AsyncMock))

    async def command(self, *args, user=42):
        await bot.cmd_combine(SimpleNamespace(effective_user=SimpleNamespace(id=user)), SimpleNamespace(args=args))

    async def test_switch_and_query(self):
        await self.command()
        self.assertIn('分开', self.reply.call_args.args[1])
        self.assertIsNone(storage.get_setting('ai_combine_push'))
        await self.command('ON')
        storage.init_db()
        self.assertTrue(bot._combine_enabled())
        await self.command('off')
        self.assertFalse(bot._combine_enabled())

    async def test_reject_unknown_or_unprivileged(self):
        await self.command('on', user=1)
        self.reply.assert_not_called()
        await self.command('invalid')
        await self.command('on','off')
        self.assertIsNone(storage.get_setting('ai_combine_push'))

    async def test_mixed_queue(self):
        await self.command('on')
        for n, mode in enumerate((False, True)):
            post = dict(title='sale', source='s', post_id=str(n), link='l', category='trade', author='a', _combine=mode)
            storage.enqueue_delivery('s:'+str(n),post,['kw'])
        items = [(row['post_key'],row['post'],row['keywords']) for row in storage.pending_deliveries()]
        with patch.object(bot.ai,'is_enabled',return_value=True), patch.object(bot,'_finish_pending_ai') as later, \
                patch.object(bot,'_analyze_post',return_value=(items[1][1],'analysis')), \
                patch.object(bot,'_deliver_notification',return_value=(True,[])) as send:
            await bot._deliver_posts(None, items)
        self.assertEqual([c.args[3] for c in send.await_args_list], [None,'analysis'])
        later.assert_awaited_once()
        self.assertEqual(later.await_args.args[1], 's:0')
