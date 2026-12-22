"""回归：技术讨论里的“中转/转发”不应被当作交易意图。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import monitor  # noqa: E402


class TradeIntentTest(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
