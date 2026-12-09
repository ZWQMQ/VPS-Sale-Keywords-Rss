import os, tempfile, unittest
from unittest.mock import AsyncMock, patch
import ai, bot, config, storage

class Reliability(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  self.tmp=tempfile.TemporaryDirectory(); self.old=config.DATABASE_PATH; config.DATABASE_PATH=os.path.join(self.tmp.name,'db'); ai._active_provider='primary'
  self.addCleanup(self.tmp.cleanup); self.addCleanup(setattr,config,'DATABASE_PATH',self.old)
 async def test_backup_failure_tries_primary_and_records(self):
  ai._active_provider='backup'
  async def call(post,history,provider):
   if provider=='backup': raise ai.AIAnalysisError('timeout')
   return '【概况】正常'
  with patch.object(ai,'is_enabled',return_value=True),patch.object(ai,'_analyze_provider',side_effect=call):
   self.assertEqual(await ai.analyze({}), '【概况】正常'); self.assertEqual(ai.active_provider(),'primary'); self.assertEqual(storage.pending_ai_switch_event()['current'],'primary')
 async def test_both_failed_retains_backup(self):
  ai._active_provider='backup'
  with patch.object(ai,'is_enabled',return_value=True),patch.object(ai,'_analyze_provider',new=AsyncMock(side_effect=ai.AIAnalysisError('timeout'))):
   with self.assertRaisesRegex(ai.AIAnalysisError,'备用模型失败.*主模型失败'): await ai.analyze({})
   self.assertEqual(ai.active_provider(),'backup')
 async def test_notice_retry_survives_reopen_no_duplicate_success(self):
  ai._switch('backup','test'); ctx=type('C',(),{'bot':object()})()
  tg=AsyncMock(side_effect=[True]); hook=AsyncMock(side_effect=[False,True])
  with patch.object(bot,'_send_with_retry',tg),patch.object(bot,'_forward_to_webhooks',hook),patch.object(bot.webhook,'is_configured',return_value=True):
   await bot.ai_switch_notifications(ctx); self.assertEqual(storage.pending_ai_switch_event()['tg_done'],1)
   await bot.ai_switch_notifications(ctx); self.assertIsNone(storage.pending_ai_switch_event()); self.assertEqual(tg.await_count,1)
 async def test_aitest_rejects_bad_and_selects_backup(self):
  with patch.object(ai,'is_enabled',return_value=True),patch.object(ai,'backup_configured',return_value=True),patch.object(ai,'_analyze_provider',new=AsyncMock(side_effect=ai.AIAnalysisError('空响应'))) as call:
   ok,detail=await ai.test_connection('backup'); self.assertFalse(ok); self.assertIn('空响应',detail); self.assertEqual(call.await_args.args[2],'backup')
