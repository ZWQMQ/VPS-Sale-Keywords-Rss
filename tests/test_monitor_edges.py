import os,sys,unittest, asyncio
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import monitor
class MonitorEdgesTest(unittest.TestCase):
    def test_category_uses_first_known_tag(self):
        raw='''<?xml version="1.0"?><rss><channel><item><guid>1</guid><title>交易帖</title><link>https://example.com/t/1</link><category>brand</category><category>交易</category></item></channel></rss>'''
        rows=monitor._parse_entries(raw,{"key":"x","name":"X","kind":"generic"});self.assertEqual(rows[0]["category"],"交易")
    def test_invalid_feed_raises(self):
        with self.assertRaises(ValueError): monitor._parse_entries('not an rss feed',{"key":"x","name":"X","kind":"generic"})
    def test_matching_ignores_keywords_inside_title_url(self):
        self.assertFalse(monitor.matches(monitor.strip_links('https://example.com/halo'),'halo'));self.assertTrue(monitor.matches(monitor.strip_links('出售 halo https://example.com/halo'),'halo'))
    def test_blacklist_ignores_keyword_inside_title_url(self):
        self.assertIsNone(monitor.is_blacklisted({"title":"https://example.com/domain","summary":"","source":"x"},[{"keyword":"domain","enabled":True}]))
    def test_source_slug_supports_source_mapping(self): self.assertEqual(monitor.source_slug('custom','trade',{"category_slugs":{"trade":"sales"}}),'sales')
    def test_valid_empty_feed_is_allowed(self):
        rows=monitor._parse_entries('<rss><channel></channel></rss>',{"key":"x","name":"X","kind":"generic"})
        self.assertEqual(rows,[])
    def test_html_feed_is_rejected(self):
        with self.assertRaises(ValueError): monitor._parse_entries('<html><body>oops</body></html>',{"key":"x","name":"X","kind":"generic"})
    def test_category_skips_unknown_tags(self):
        raw='<rss><channel><item><guid>1</guid><title>x</title><link>https://e/t/1</link><category>brand</category><category>交易</category></item></channel></rss>'
        self.assertEqual(monitor._parse_entries(raw,{"key":"x","name":"X","kind":"generic"})[0]["category"],"交易")
    def test_validate_rule(self):
        with self.assertRaises(ValueError): monitor.validate_rule('', 'substring')
        with self.assertRaises(ValueError): monitor.validate_rule('[', 'regex')
        with self.assertRaises(ValueError): monitor.validate_rule('x', 'glob')
if __name__=='__main__': unittest.main()
