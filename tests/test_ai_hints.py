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


class RemainingHintTest(unittest.TestCase):
    def test_expiry_year_is_preserved(self) -> None:
        post = {
            "title": "出一台7刀的racknerd vps",
            "summary": (
                "限时特惠-768MBKVMVPS-洛杉矶2020年黑色星期五注册日期11/26/2020"
                "循环年缴7.38美元下次到期日12/26/2027付款方式Stripe支付宝200元"
            ),
            "content": "",
        }
        hint = ai._remaining_hint(post, "2026-12-07", "1 USD≈6.67 CNY（自动获取）")
        self.assertIn("2027-12-26", hint)
        self.assertIn("剩余 384 天", hint)
        self.assertIn("7.76 USD", hint)
        self.assertIn("￥51.79", hint)
        self.assertIn("不要按其他年份折算", hint)

    def test_registration_date_is_not_used_as_expiry(self) -> None:
        post = {"title": "x", "summary": "注册日期11/26/2020 循环年缴7.38美元", "content": ""}
        self.assertEqual(ai._remaining_hint(post, "2026-12-07", ""), "")

    def test_cny_renewal_is_not_treated_as_usd(self) -> None:
        post = {"title": "x", "summary": "年付 49元 下次到期日12/26/2027", "content": ""}
        self.assertEqual(ai._remaining_hint(post, "2026-12-07", ""), "")


if __name__ == "__main__":
    unittest.main()
