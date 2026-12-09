import unittest

import monitor


class SectionFilterTests(unittest.TestCase):
    def test_trade_section_passes(self):
        self.assertTrue(monitor.section_allows("trade", {"trade"}, "随便标题", False))

    def test_sale_post_in_other_section_passes(self):
        for title in ("【35 溢价 包 push 出】hkcloudx 迁移款", "40出 wawo pis 222",
                      "慢出年付6刀hkcloudx的迁移款", "剩余价值15总价50包push"):
            self.assertTrue(monitor.section_allows("daily", {"trade"}, title, False), title)

    def test_chatter_in_other_section_blocked(self):
        for title in ("灵车hopeheberg快一个月了，工单还没回", "自建破甲AI机器人分享", "刷了下苹果 索然无味"):
            self.assertFalse(monitor.section_allows("daily", {"trade"}, title, False), title)

    def test_missing_category_keeps_old_rules(self):
        self.assertFalse(monitor.section_allows(None, {"trade"}, "【出】某机器", False))
        self.assertTrue(monitor.section_allows(None, {"trade"}, "【出】某机器", True))
        self.assertTrue(monitor.section_allows(None, None, "任何标题", False))


if __name__ == "__main__":
    unittest.main()
