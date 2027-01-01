"""回归：技术讨论里的“中转/转发”不应被当作交易意图。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import monitor  # noqa: E402


class TradeIntentTest(unittest.TestCase):
    def test_discussion_and_price_questions_are_not_sales(self):
        for title in (
            '各位大佬，绿云到底有没有放出过日本软银的1313鸡',
            '绿云今年出那个3.2刀年付多少能收到？',
            '绿云这款多少钱能收到？',
        ):
            with self.subTest(title=title):
                self.assertTrue(monitor.is_buy_inquiry(title))
                self.assertFalse(monitor.has_trade_intent(title))
                self.assertFalse(monitor.section_allows('日常', {'trade'}, title, False))
        self.assertFalse(monitor.is_buy_inquiry('请问多久能收到通知？'))

    def test_launch_news_is_not_a_sale(self):
        for title in ('[快讯]nobrand将推出神秘的g8三网优化jp/sg', 'NoBrand 推出 G8 新套餐'):
            with self.subTest(title=title):
                self.assertTrue(monitor.matches(title, 'nobrand'))
                self.assertFalse(monitor.has_trade_intent(title))
                self.assertFalse(monitor.section_allows('info', {'trade'}, title, False))
        for title in ('出一台 NoBrand G8', 'NoBrand 推出 G8，转让旧款 G7', '出刚推出的 NoBrand G8'):
            with self.subTest(title=title):
                self.assertTrue(monitor.has_trade_intent(title))
                # 非目标版块不因“出售”字样直接放行，须交给 AI 交易门禁复判。
                self.assertFalse(monitor.section_allows('info', {'trade'}, title, False))

    def test_daily_premium_discussions(self):
        for title in (
            '最近鸡荒？绿云，hosthatch 溢价好猛！',
            '绿云软银22222内存翻倍款现在大概溢价多少？',
            '绿元GreenCloud Storage-0.5TB三年付翻倍版  现在溢价多少',
            'CCS 3核4G 60G硬盘   年付21U   洛杉矶机器，现在大概溢价多少啊，？？我有一台准备把服务迁移到日本绿云，',
            '没想到，买的溢价最高的机器居然是RN',
            '最近RN怎么溢价这么猛，都溢价一两百',
            '绿云溢价 500 元，合理吗？',
        ):
            with self.subTest(title=title):
                self.assertFalse(monitor.has_trade_intent(title))
                self.assertFalse(monitor.section_allows('daily', {'trade'}, title, False))
                self.assertTrue(monitor.section_allows('trade', {'trade'}, title, False))

    def test_premium_with_explicit_trade_action(self):
        for title in ('溢价400出绿云', '绿云溢价转让', '溢价 200 元卖绿云', '溢价收 V.PS 东京'):
            with self.subTest(title=title):
                self.assertFalse(monitor.section_allows('日常', {'trade'}, title, False))
        self.assertEqual(monitor.is_blacklisted({'title':'溢价收绿云'}, [{'keyword':'收'}]), '收')

    def test_network_relay_is_not_trade_intent(self):
        title = "阿里云59一年的200兆服务器想拿来做sharkode中转，可行吗？？？"
        self.assertFalse(monitor.has_trade_intent(title))
        self.assertFalse(monitor.section_allows("技术", {"trade"}, title, False))

    def test_forwarding_words_are_not_trade_intent(self):
        for title in ("关于流量转发的一些问题", "如何设置中转节点", "转发规则求助"):
            with self.subTest(title=title):
                self.assertFalse(monitor.has_trade_intent(title))

    def test_egress_words_are_not_trade_intent(self):
        for title in ("CDT香港，你们搭配什么出口？", "出站流量怎么走", "请问香港出口IP是哪个"):
            with self.subTest(title=title):
                self.assertFalse(monitor.has_trade_intent(title))
                self.assertFalse(monitor.section_allows("日常", {"trade"}, title, False))

    def test_non_trade_single_char_words_are_not_trade_intent(self):
        for title in (
            "这个售后怎么处理",
            "售前咨询一下",
            "售票系统怎么部署",
            "转换器推荐",
            "转码参数怎么设置",
            "端口转发和转接区别",
            "文章转载来源",
            "出现断流问题",
            "出问题了怎么排查",
            "节点出站速度测试",
            "流转日志在哪里看",
            "已售出封贴",
        ):
            with self.subTest(title=title):
                self.assertFalse(monitor.has_trade_intent(title))

    def test_real_sale_single_char_words_still_work(self):
        for title in ("出售绿云东京", "售价100出绿云", "转让绿云东京", "转售一台绿云"):
            with self.subTest(title=title):
                self.assertTrue(monitor.has_trade_intent(title))

    def test_real_sale_titles_still_have_trade_intent(self):
        for title in ("出绿云东京 4C4G", "溢价收 V.PS 东京", "剩余价值出 V6VPS", "绿云 4TB 转让"):
            with self.subTest(title=title):
                self.assertTrue(monitor.has_trade_intent(title))

    def test_taxi_nickname_is_not_trade_intent(self):
        """“出租车”是 TAXI 的中文昵称，不代表出售；不能因此放行非交易区帖子。"""
        for title in (
            "NQ  出租车taxi la only v6",
            "出租车TAXI la only v6  TQ➕测速",
            "出租车新机 6刀年付 v6only",
        ):
            with self.subTest(title=title):
                self.assertFalse(monitor.has_trade_intent(title))
                self.assertFalse(monitor.section_allows("review", {"trade"}, title, False))
                self.assertFalse(monitor.section_allows("测评", {"trade"}, title, False))

    def test_taxi_nickname_still_allowed_when_title_has_sale_intent(self):
        for title in (
            "跟风70出 出租车 TAXI v6 only 6刀/年 带共享V4",
            "【出鸡】原价push出一个出租车Taxi 年付 30刀/年",
        ):
            with self.subTest(title=title):
                self.assertTrue(monitor.has_trade_intent(title))
                self.assertFalse(monitor.section_allows("review", {"trade"}, title, False))

    def test_non_trade_section_never_bypasses_ai_by_sale_wording(self):
        for title in (
            "2027年第一天庆祝2026最后时刻开出的阿里云cdt",
            "出一台阿里云CDT",
            "阿里云CDT溢价转让",
        ):
            with self.subTest(title=title):
                self.assertFalse(monitor.section_allows("日常", {"trade"}, title, False))
        self.assertTrue(monitor.section_allows("交易", {"trade"}, "出一台阿里云CDT", False))
        self.assertFalse(monitor.section_allows("日常", {"trade"}, "2027年第一天庆祝2026最后时刻开出的阿里云cdt", False))

    def test_taxi_nickname_still_matches_keyword_but_gate_rejects_review(self):
        title = "NQ  出租车taxi la only v6"
        self.assertTrue(monitor.matches(title, "taxi"))
        self.assertFalse(monitor.section_allows("review", {"trade"}, title, False))


if __name__ == "__main__":
    unittest.main()
