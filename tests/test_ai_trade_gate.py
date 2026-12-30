"""交易门禁分类 JSON 解析回归测试。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai


class TradeGateTest(unittest.TestCase):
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
