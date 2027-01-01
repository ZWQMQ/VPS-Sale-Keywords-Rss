"""回归：标题同时出现“出”和“收”时，不应被“收”黑名单误杀。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import monitor  # noqa: E402


class ShouBlacklistTest(unittest.TestCase):
    def setUp(self):
        self.rules = [{"keyword": "收", "match_mode": "substring", "enabled": True}]

    def test_pure_buy_request_is_blocked(self):
        self.assertEqual(monitor.is_blacklisted({"title": "收个绿云香港 2核4G"}, self.rules), "收")
        self.assertEqual(monitor.is_blacklisted({"title": "溢价收绿云香港"}, self.rules), "收")

    def test_sale_title_with_both_verbs_is_not_blocked(self):
        self.assertIsNone(monitor.is_blacklisted({"title": "出绿云香港，收DMIT"}, self.rules))
        self.assertIsNone(monitor.is_blacklisted({"title": "收DMIT，出绿云香港"}, self.rules))
        self.assertIsNone(monitor.is_blacklisted({"title": "收的绿云香港出"}, self.rules))

    def test_buy_solicitation_phrases_still_blocked(self):
        for title in (
            "收绿云，有出的联系",
            "收绿云，出的私",
            "收绿云，出价500",
            "收绿云，有的出",
            "收绿云，卖的私",
        ):
            with self.subTest(title=title):
                self.assertEqual(monitor.is_blacklisted({"title": title}, self.rules), "收")

    def test_non_buy_received_item_still_safe(self):
        self.assertIsNone(monitor.is_blacklisted({"title": "出绿云，刚收的机器"}, self.rules))


if __name__ == "__main__":
    unittest.main()
