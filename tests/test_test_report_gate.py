"""回归：技术区的 TQ/NQ 测试报告不能被“清仓”等词当作交易帖放行。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bot  # noqa: E402
import monitor  # noqa: E402


class TestReportGateTest(unittest.TestCase):
    def test_tq_report_in_tech_is_not_trade(self):
        title = "【tq】akile hklite 番茄清仓"
        self.assertTrue(monitor.is_test_report_title(title))
        self.assertTrue(bot._is_test_report_title(title))
        self.assertFalse(monitor.has_trade_intent(title))
        self.assertFalse(monitor.section_allows("技术", {"trade"}, title, False))
        self.assertFalse(monitor.section_allows("review", {"trade"}, title, False))

    def test_report_markers_do_not_grant_trade_intent(self):
        for title in (
            "[TQ] Akile HKLite 清仓",
            "【NQ】绿云 闪购 清仓 测评",
            "Akile HKLite 晚高峰复测 清仓",
            "Akile 测速报告 清仓",
            "Akile 测试报告 清仓",
            "Akile 留档 清仓",
            "TCPQuality Akile HKLite 清仓",
            "NodeQuality Akile 清仓",
        ):
            with self.subTest(title=title):
                self.assertTrue(monitor.is_test_report_title(title))
                self.assertFalse(monitor.has_trade_intent(title))
                self.assertFalse(monitor.section_allows("技术", {"trade"}, title, False))

    def test_sale_posts_with_benchmark_links_still_work(self):
        for title in (
            "出 v6vps 带NQ+TQ 测试报告",
            "【出】V6VPS HK 独立v4 带 TQ/NQ",
            "出readydedis bf2026.m16g黑五款 6c16g 320g 12T NQ $8/月",
            "出 v6vps 本站 v4三网优化 4.76刀/月",
        ):
            with self.subTest(title=title):
                self.assertFalse(monitor.is_test_report_title(title))
                self.assertTrue(monitor.has_trade_intent(title))
                self.assertTrue(bot._is_test_report_title(title) is False)


if __name__ == "__main__":
    unittest.main()
