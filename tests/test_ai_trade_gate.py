"""交易门禁分类 JSON 解析回归测试。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai
import monitor


class TradeGateTest(unittest.TestCase):
    def test_report_exclusion_before_ai(self):
        for prefix in ("NQ", "TQ"):
            title = f"{prefix} V.ps 德国 三网优化 45o/三年"
            for category in ("review", "测评", "info", None):
                self.assertTrue(monitor.exclude_trade_report({"trade"}, category, title))
        self.assertTrue(monitor.exclude_trade_report({"trade"}, "review", "V.ps 德国 45欧"))

    def test_sales_and_review_subscriptions_preserved(self):
        self.assertFalse(monitor.exclude_trade_report({"trade"}, "info", "出一台 V.ps 附 NQ 测试"))
        self.assertFalse(monitor.exclude_trade_report({"review"}, "review", "NQ V.ps"))
        self.assertFalse(monitor.exclude_trade_report(None, "review", "NQ V.ps"))

    def test_parse_valid_json_and_clamp_confidence(self):
        self.assertEqual(ai._parse_trade_classification(
            "```json\n{\"label\":\"trade\",\"confidence\":1.2}\n```"
        ), {"label": "trade", "confidence": 1.0})

    def test_unknown_label_is_safe_discussion(self):
        self.assertEqual(ai._parse_trade_classification(
            '{"label":"maybe","confidence":0.9}'
        ), {"label": "discussion", "confidence": 0.9})

    def test_invalid_json_is_rejected(self):
        with self.assertRaises(ai.AIAnalysisError):
            ai._parse_trade_classification("这不是 JSON")


if __name__ == "__main__":
    unittest.main()
