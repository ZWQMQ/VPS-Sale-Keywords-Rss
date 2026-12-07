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


class PremiumHintTest(unittest.TestCase):
    def test_sell_at_remaining_value_is_not_premium(self) -> None:
        post = {
            "title": "剩余价值 90元出绿云 SG10GbpsStorage0.5TB 新加坡小盘机，500G 硬盘，25 美元续费",
            "summary": "",
        }
        hint = ai._premium_hint(post)
        self.assertIn("按剩余价值原价出售", hint)
        self.assertIn("溢价为 0", hint)
        self.assertNotIn("出售价 = 剩余价值 + 90", hint)

    def test_explicit_plus_is_premium(self) -> None:
        hint = ai._premium_hint({"title": "剩余价值+90 出绿云 SG", "summary": ""})
        self.assertIn("出售价 = 剩余价值 + 90", hint)

    def test_kw_premium(self) -> None:
        hint = ai._premium_hint({"title": "溢价200 出 RN 小鸡", "summary": ""})
        self.assertIn("溢价就是 200", hint)

    def test_leading_plus_tag(self) -> None:
        hint = ai._premium_hint({"title": "+150 出 racknerd 1c1g", "summary": ""})
        self.assertIn("溢价就是 150", hint)

    def test_no_trade_word_no_hint(self) -> None:
        self.assertEqual(ai._premium_hint({"title": "剩余价值 90 的机器", "summary": ""}), "")


if __name__ == "__main__":
    unittest.main()
