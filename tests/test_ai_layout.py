from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

if "dotenv" not in sys.modules:
    dotenv = types.ModuleType("dotenv")
    dotenv.load_dotenv = lambda *args, **kwargs: None
    sys.modules["dotenv"] = dotenv

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ai  # noqa: E402


class LayoutMarketTest(unittest.TestCase):
    def test_multi_links_split_into_lines(self) -> None:
        text = (
            "【概况】商品：腾讯云无忧225\n\n"
            "【行情】2026-12-02，有人求购腾讯云无忧225，出价溢价￥600："
            "https://www.nodeseek.com/post-1083339-1；2026-12-02，有人求购无忧225，"
            "出价溢价￥700或￥1200，按实例创建时间区分："
            "https://www.nodeseek.com/post-1081424-3"
        )
        out = ai._layout_market(text)
        market = out.split("【行情】", 1)[1]
        items = [line for line in market.splitlines() if line.strip()]
        self.assertEqual(len(items), 2)
        self.assertTrue(items[0].endswith("https://www.nodeseek.com/post-1083339-1"))
        self.assertTrue(items[1].endswith("https://www.nodeseek.com/post-1081424-3"))
        self.assertTrue(items[1].startswith("2026-12-02"))

    def test_single_link_line_keeps_tail_punct_removed(self) -> None:
        text = "【概况】商品：A\n\n【行情】2026-12-02，挂牌￥133：https://sb.sb/t/25709。"
        out = ai._layout_market(text)
        self.assertTrue(out.endswith("https://sb.sb/t/25709"))

    def test_no_market_section_untouched(self) -> None:
        text = "【概况】商品：A\n价格：￥1"
        self.assertEqual(ai._layout_market(text), text)

    def test_tail_punct_stripped(self) -> None:
        self.assertEqual(ai._strip_tail_punct("商品：A，溢价￥148.21。"), "商品：A，溢价￥148.21")
        self.assertEqual(ai._strip_tail_punct("未查到；"), "未查到")
        self.assertEqual(ai._strip_tail_punct("链接https://a.b/c"), "链接https://a.b/c")


if __name__ == "__main__":
    unittest.main()
