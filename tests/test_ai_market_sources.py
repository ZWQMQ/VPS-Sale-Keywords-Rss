"""回归：NQ/TQ 等测试报告不应被当作行情来源。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bot  # noqa: E402
import config  # noqa: E402


class MarketSourceTest(unittest.TestCase):
    def test_test_report_titles_are_detected(self):
        for title in (
            "[TQ/NQ] V6VPS - HK 独立IPv4 中国优化 300Mb $5.99 / 月",
            "[TQ+NQ]晚高峰复测V6VPS HK独立v4三网优化款【4.8u/月】",
            "[2026.12.12] TQ测试 V6VPS HK 独立IPv4 中国优化 $4.8/月",
            "[NQ] 留档 V.PS 东京4C4G40G 1T 99欧一年",
            "【NQ】月付 $0.6/月 迁移到v6vps之后的 HKcloudX",
            "晚高峰复测 V6VPS HK 独立v4",
        ):
            with self.subTest(title=title):
                self.assertTrue(bot._is_test_report_title(title))

    def test_sale_posts_with_test_links_are_kept(self):
        for title in (
            "出 v6vps 本站 v4三网优化 4.76刀/月",
            "出readydedis bf2026.m16g黑五款 6c16g 320g 12T NQ $8/月",
            "出 v6vps 带NQ+TQ 测试报告",
            "【出】V6VPS HK 独立v4 带 TQ/NQ",
        ):
            with self.subTest(title=title):
                self.assertFalse(bot._is_test_report_title(title))

    def test_history_filter_keeps_sale_and_labels_test_reports(self):
        rows = [
            {"source": "nodeseek", "title": "[TQ+NQ]晚高峰复测V6VPS HK独立v4", "summary": "", "link": "https://example.com/test"},
            {"source": "nodeseek", "title": "出 v6vps 本站 v4三网优化 4.76刀/月", "summary": "", "link": "https://example.com/sale"},
        ]
        filtered = bot._filter_history(rows, "v6vps")
        self.assertEqual({row["link"] for row in filtered}, {"https://example.com/test", "https://example.com/sale"})
        history = bot._format_history(filtered)
        self.assertIn("- [评测] [TQ+NQ]晚高峰复测V6VPS", history)
        self.assertIn("- [nodeseek] 出 v6vps", history)

    def test_prompt_forbids_test_reports_as_market_evidence(self):
        prompt = config.AI_SYSTEM_PROMPT
        self.assertIn("NQ/TQ", prompt)
        self.assertIn("不是行情", prompt)
        self.assertIn("出售帖正文附带 NQ/TQ 测试链接不影响该出售帖", prompt)
        self.assertIn("【评测】", prompt)
        self.assertIn("必须", prompt)

    def test_history_tokens_include_region_codes(self):
        tokens = bot._history_tokens("总价140出datawave hk 黑五 108/年付 包push")
        self.assertIn("datawave", tokens)
        self.assertIn("hk", tokens)

    def test_history_tokens_split_compact_brand_and_region(self):
        tokens = bot._history_tokens("［出］33.75实际支付剩余价值出taxisg5刀，刚刚开机的。")
        self.assertIn("taxi", tokens)
        self.assertIn("sg", tokens)


if __name__ == "__main__":
    unittest.main()
