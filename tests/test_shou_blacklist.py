import unittest

import monitor

BL = [{"keyword": "收", "enabled": True, "source": None, "match_mode": "substring"}]


class ShouBlacklistTests(unittest.TestCase):
    def blocked(self, title):
        return monitor.is_blacklisted({"title": title, "summary": ""}, BL) == "收"

    def test_sale_posts_mentioning_bought_items_pass(self):
        for title in (
            "出一个台刚收的hostdzire 2c3g 1T的咖喱大盘鸡，年付25刀，摸了摸原价200出",
            "【已出】出一个台刚收的hostdzire，原价200出",
            "(出，已经预定)绿云 JP10GbpsStorage-1 Greencloud 2C3G",
            "机器刚收的，有了没什么用想卖",
        ):
            self.assertFalse(self.blocked(title), title)

    def test_buy_requests_still_blocked(self):
        for title in (
            "【收】+25收云悠2周年",
            "溢价150收一个干杯家宽2号线",
            "+5200收： DMIT的活动鸡Fontana有没有人出？",
            "收一个单字符域名。纯属兴趣。报价私聊我",
            "30+剩余价值收个v6vps 0.6月付",
            "（接盘侠收机）溢价666收个lax",
            "［收］V.PS Frankfurt",
        ):
            self.assertTrue(self.blocked(title), title)

    def test_non_buy_words_without_sale_not_allowed(self):
        for title in (
            "为什么很多商家只支持最贵的trc20收款",
            "恒生HK 不然收管理费",
            "我怎么感觉他要收其他费用了？",
            "AWS 免费的比不少收费的还要好",
        ):
            self.assertTrue(self.blocked(title), title)


if __name__ == "__main__":
    unittest.main()
