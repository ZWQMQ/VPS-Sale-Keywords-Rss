"""回归：兼容模型把【概况】/【行情】写成纯文本标题。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai  # noqa: E402


class SectionHeaderTest(unittest.TestCase):
    def test_plain_headers_are_normalized(self):
        raw = (
            "概况：商品：VPS，GreenCloud 绿云 BudgetKVMHK2-2，2核4G，香港；续费价：5美元/月→￥33.5/月\n"
            "行情：\n"
            "2023年7月，绿云香港 BudgetKVMHK-2 挂牌70元：https://www.nodeseek.com/post-6133-1"
        )
        fixed = ai._normalize_section_headers(raw)
        self.assertTrue(fixed.startswith("【概况】商品："))
        self.assertIn("\n【行情】\n", fixed)

    def test_existing_bracketed_headers_are_unchanged(self):
        text = "【概况】商品：VPS\n\n【行情】\n2023年7月，测试：https://example.com/post/1"
        self.assertEqual(ai._normalize_section_headers(text), text)

    def test_markdown_and_ascii_colon_are_normalized(self):
        raw = "### **概况**: 商品：VPS\n**行情**：\n2023年7月，测试：https://example.com/post/1"
        fixed = ai._normalize_section_headers(raw)
        self.assertTrue(fixed.startswith("【概况】商品：VPS"))
        self.assertIn("\n【行情】\n", fixed)

    def test_mid_sentence_words_are_not_touched(self):
        text = "【概况】商品：VPS\n\n【行情】\n这里提到概况：不是标题"
        self.assertEqual(ai._normalize_section_headers(text), text)


class ReviewSectionLayoutTest(unittest.TestCase):
    def test_plain_review_header_is_normalized(self):
        fixed = ai._normalize_section_headers("【概况】商品：VPS\n\n【行情】\n行情行\n评测：\n测试行")
        self.assertIn("\n【评测】\n测试行", fixed)

    def test_market_layout_keeps_review_separate(self):
        text = (
            "【概况】商品：VPS\n\n"
            "【行情】2026-12-19，挂牌：https://example.com/sale\n"
            "【评测】2026-12-18，测试：https://example.com/test1\n"
            "2026-12-17，复测：https://example.com/test2"
        )
        fixed = ai._layout_market(text)
        self.assertEqual(
            fixed,
            "【概况】商品：VPS\n\n"
            "【行情】2026-12-19，挂牌：https://example.com/sale\n\n"
            "【评测】2026-12-18，测试：https://example.com/test1\n"
            "2026-12-17，复测：https://example.com/test2",
        )


class MalformedPrefixTest(unittest.TestCase):
    def test_stray_bracket_prefix_is_removed(self):
        raw = "【。【概况】商品：VPS\n\n【行情】2026-12-19，挂牌：https://example.com/sale"
        fixed = ai._trim_to_section_start(ai._normalize_section_headers(raw))
        self.assertTrue(fixed.startswith("【概况】商品：VPS"))
        self.assertNotIn("【。", fixed)

    def test_prefix_before_normal_section_is_removed(self):
        raw = "乱码前缀【概况】商品：VPS\n\n【行情】2026-12-19，挂牌：https://example.com/sale"
        fixed = ai._trim_to_section_start(raw)
        self.assertTrue(fixed.startswith("【概况】"))

    def test_lone_bracket_is_rejected(self):
        with self.assertRaises(ai.AIAnalysisError):
            ai._validate_section_start(ai._normalize_section_headers("【"))

    def test_empty_section_headers_are_removed(self):
        fixed = ai._prune_empty_sections("【概况】商品：CloudCone VPS\n\n【行情】")
        self.assertEqual(fixed, "【概况】商品：CloudCone VPS")

    def test_normal_sections_keep_double_newline(self):
        text = (
            "【概况】商品：VPS\n\n"
            "【行情】2026-12-21，挂牌：https://example.com/a\n"
            "2026-12-20，成交：https://example.com/b\n\n"
            "【评测】2026-12-18，测试：https://example.com/t"
        )
        self.assertEqual(ai._prune_empty_sections(text), text)


if __name__ == "__main__":
    unittest.main()
