import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import ai


class FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 11, 2, 30, tzinfo=timezone.utc)


def render(content, title):
    with patch.object(ai, "datetime", FixedDateTime):
        content = ai._fix_expiry_rollover(content)
        content = ai._fix_remaining_value(content)
        content = ai._fix_sale_price_from_title(content, title)
        return ai._fix_premium_label(content)


class TitlePriceTests(unittest.TestCase):
    def test_leading_title_number_is_sale_price(self):
        title = "[出] 35 racknerd 1c/1g/20g/4t San Jose CA $10.29/y 到期时间 2027-02-24"
        content = (
            "【概况】商品：RackNerd VPS，美国圣何塞；出售价：$10.29/年（￥68.84）；"
            "续费价：$10.29/年（￥68.84/年）；到期日：2027-02-24；剩余价值：￥14.00；溢价：￥54.84"
        )
        fixed = render(content, title)
        self.assertIn("售价：35元", fixed)
        self.assertIn("剩余价值：￥14.15", fixed)
        self.assertIn("溢价：20.85元", fixed)

    def test_year_prefix_is_not_price(self):
        content = "【概况】售价：40元；剩余价值：12.16元；溢价：27.84元"
        self.assertEqual(render(content, "2023 rn闪购终极款"), content)

    def test_no_leading_number_untouched(self):
        content = "【概况】售价：150元；续费价：￥133.53/年；到期日：2027-11-24；剩余价值：￥127.68；溢价：22.32元"
        fixed = render(content, "[出] racknerd 1c1g")
        self.assertIn("售价：150元", fixed)

    def test_stated_remaining_far_from_formula_is_kept(self):
        content = "【概况】售价：100元；续费价：￥68.84/年；到期日：2027-02-24；剩余价值：￥5；溢价：95元"
        fixed = render(content, "100 出 racknerd")
        self.assertIn("剩余价值：￥5", fixed)
        self.assertIn("溢价：95元", fixed)


if __name__ == "__main__":
    unittest.main()
