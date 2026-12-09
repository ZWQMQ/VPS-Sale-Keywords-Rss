import asyncio
import unittest
import tempfile
import os
import storage
import config
from unittest.mock import AsyncMock, patch
import ai
import bot

class FailoverTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_db = config.DATABASE_PATH
        config.DATABASE_PATH = os.path.join(self.tmp.name, 'test.db')
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(setattr, config, 'DATABASE_PATH', self.old_db)
        ai._active_provider = 'primary'
        while ai.pop_switch_event() is not None:
            pass

    async def test_failover_and_recovery(self):
        calls = []
        async def invoke(post, history, provider):
            calls.append(provider)
            if provider == 'primary' and calls.count('primary') == 1:
                raise ai.AIAnalysisError('HTTP 503：上游服务暂不可用')
            return '【概况】正常'
        with patch.object(ai, 'is_enabled', return_value=True), patch.object(ai, 'backup_configured', return_value=True), patch.object(ai, '_analyze_provider', side_effect=invoke):
            self.assertEqual(await ai.analyze({'title': 'test'}), '【概况】正常')
            self.assertEqual(ai.active_provider(), 'backup')
            self.assertEqual(tuple(storage.pending_ai_switch_event()[k] for k in ('previous','current')), ('primary', 'backup'))
            event = storage.pending_ai_switch_event()
            storage.mark_ai_switch_delivery(event['id'], 'tg_done')
            storage.mark_ai_switch_delivery(event['id'], 'hook_done')
            await ai.analyze({'title': 'test'})
            self.assertTrue(await ai.check_primary_recovery())
            self.assertEqual(tuple(storage.pending_ai_switch_event()[k] for k in ('previous','current')), ('backup', 'primary'))
            self.assertEqual(calls, ['primary', 'backup', 'backup', 'primary'])

    async def test_both_fail_keeps_primary(self):
        with patch.object(ai, 'is_enabled', return_value=True), patch.object(ai, 'backup_configured', return_value=True), patch.object(ai, '_analyze_provider', new=AsyncMock(side_effect=ai.AIAnalysisError('HTTP 401'))):
            with self.assertRaisesRegex(ai.AIAnalysisError, '主模型失败.*备用模型失败'):
                await ai.analyze({})
            self.assertEqual(ai.active_provider(), 'primary')
            self.assertIsNone(storage.pending_ai_switch_event())

    async def test_no_backup_and_failed_recovery(self):
        with patch.object(ai, 'is_enabled', return_value=True), patch.object(ai, 'backup_configured', return_value=False), patch.object(ai, '_analyze_provider', new=AsyncMock(side_effect=ai.AIAnalysisError('超时'))):
            with self.assertRaisesRegex(ai.AIAnalysisError, '超时'):
                await ai.analyze({})
            ai._active_provider = 'backup'
            self.assertFalse(await ai.check_primary_recovery())
            self.assertEqual(ai.active_provider(), 'backup')
            self.assertIsNone(storage.pending_ai_switch_event())

    async def test_notice_to_both_channels(self):
        ai._switch('backup', 'HTTP 503')
        context = type('Ctx', (), {'bot': object()})()
        with patch.object(bot, '_send_with_retry', new=AsyncMock(return_value=True)) as tg, patch.object(bot, '_forward_to_webhooks', new=AsyncMock(return_value=True)) as hook, patch.object(bot.webhook, 'is_configured', return_value=True):
            await bot.ai_switch_notifications(context)
            self.assertIn('主模型 → 备用模型', tg.await_args.args[2])
            self.assertIn('HTTP 503', hook.await_args.args[0])
            self.assertIsNone(storage.pending_ai_switch_event())

if __name__ == '__main__':
    unittest.main()
