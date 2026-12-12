import json
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
import bot, config, storage, webhook

class Response:
 def __init__(self,status,body): self.status=status; self.body=body
 async def __aenter__(self): return self
 async def __aexit__(self,*args): pass
 async def text(self): return self.body
class Session:
 def __init__(self,status,body): self.status=status; self.body=body
 def post(self,*args,**kw): return Response(self.status,self.body)

class Tests(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  self.tmp=tempfile.TemporaryDirectory(); self.old=config.DATABASE_PATH
  config.DATABASE_PATH=os.path.join(self.tmp.name,'db')
  posts=patch.object(config,'POSTS_DB_PATH',os.path.join(self.tmp.name,'posts.db')); posts.start(); self.addCleanup(posts.stop)
  storage.init_db()
  self.addCleanup(self.tmp.cleanup); self.addCleanup(setattr,config,'DATABASE_PATH',self.old)
 async def test_wecom_business_status(self):
  with patch.object(webhook.asyncio,'sleep',new=AsyncMock()):
   for status,body,expected in [(200,'{"errcode":0}',True),(200,'{"errcode":40008}',False),(200,'{}',False),(200,'invalid',False),(500,'{}',False),(200,'{"errcode":"0"}',False)]:
    result=await webhook._post_one(Session(status,body),{'name':'mock','type':'wecom','url':'http://example'},'test')
    self.assertEqual(result,expected,(status,body))
   self.assertTrue(await webhook._post_one(Session(200,'not json'),{'name':'mock','type':'generic','url':'http://example'},'test'))
 async def test_later_event_not_starved(self):
  for i in range(45): storage.add_ai_switch_event('primary','backup',str(i))
  tg=AsyncMock(return_value=False); hook=AsyncMock(return_value=True)
  context=type('C',(),{'bot':None})()
  with patch.object(bot,'_send_with_retry',tg),patch.object(bot,'_forward_to_webhooks',hook),patch.object(bot.webhook,'is_configured',return_value=True),patch('bot.time.time',return_value=1000.0):
   for i in range(3): await bot.ai_switch_notifications(context)
  rows=storage.pending_ai_switch_events(100)
  self.assertEqual(len(rows),45); self.assertTrue(all(row['hook_done'] for row in rows)); self.assertEqual(hook.await_count,45)
  self.assertEqual(tg.await_count,45)
 async def test_due_order_uses_earliest_due_channel(self):
  for i in range(21): storage.add_ai_switch_event('primary','backup',str(i))
  for row in storage.pending_ai_switch_events(20):
   storage.record_ai_switch_failure(row['id'],'tg',1,100)
   storage.mark_ai_switch_delivery(row['id'],'hook')
  due=storage.due_ai_switch_events(100,20)
  self.assertEqual(due[0]['reason'],'20')
