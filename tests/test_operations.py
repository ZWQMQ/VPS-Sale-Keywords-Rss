import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, AsyncMock

import bot
import config
import health
import monitor
import storage


class Operations(unittest.IsolatedAsyncioTestCase):
    def test_config(self):
        for sources in [[{'feed_url':'bad'}], [{'feed_url':'https://x', 'key':'dup'}]*2,
                        [{'feed_url':'https://x', 'enabled':'false'}]]:
            with patch.dict(os.environ, SOURCES_JSON=json.dumps(sources)), self.assertRaises(ValueError):
                config._load_sources()
        with patch.dict(os.environ, POLL_INTERVAL='-1'), self.assertRaisesRegex(ValueError,'POLL_INTERVAL'):
            config._number('POLL_INTERVAL', 15)

    def test_heartbeat_and_readonly_db_check(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(health,'PULSE',Path(tmp)/'hb.json'), patch.multiple(
                config, DATABASE_PATH=tmp+'/c.db', POSTS_DB_PATH=tmp+'/p.db'):
            storage.init_db()
            health.heartbeat()
            self.assertTrue(health.healthy())
            health.PULSE.write_text('{"time":0}')
            self.assertFalse(health.healthy())

    async def test_source_mapping_and_session(self):
        src = dict(key='demo', default_category='trade', category_param=True)
        with patch.object(monitor,'fetch_source',new_callable=AsyncMock, return_value=[]) as fetch:
            with self.assertRaises(ValueError):
                await bot._fetch_source_entries(src, [])
            src['category_slugs'] = {'trade':'sales'}
            await bot._fetch_source_entries(src, [])
            fetch.assert_awaited_once_with(src,'sales')
        session = await monitor._get_session()
        self.assertIs(session, await monitor._get_session())
        await monitor.close_session()
        self.assertTrue(session.closed)

    def test_link_and_id(self):
        self.assertIn('halo', monitor.strip_links('https://example.com/p,halo'))
        ids = {monitor._extract_post_id({'link': 'https://x/p?id=2&utm_source='+s},'generic') for s in ('a','b')}
        self.assertEqual(ids, {'https://x/p?id=2'})
        with self.assertRaises(ValueError):
            monitor._parse_entries('<rss><channel><item>', {'key':'demo','name':'Demo'})
