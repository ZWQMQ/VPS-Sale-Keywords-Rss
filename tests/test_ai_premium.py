import unittest

import ai


class PremiumLabelTests(unittest.TestCase):
    def test_reported_case_premium_not_discount(self):
        content = (
            "【概况】商品：Wawo Pis 222 盲盒中杯，2C2G25G，香港；售价：40元；"
            "续费：222元/年；到期日：2026-12-29；剩余价值：12.16元；折价：27.84元\n\n"
            "【行情】2026-03-02，同款：https://www.nodeseek.com/post-563128-1"
        )
        fixed = ai._fix_premium_label(content)
        self.assertIn("溢价：27.84元", fixed)
        self.assertNotIn("折价", fixed)
        self.assertIn("https://www.nodeseek.com/post-563128-1", fixed)

    def test_discount_when_price_below_remaining(self):
        content = "【概况】售价：10元；剩余价值：12.16元；溢价：2.16元"
        self.assertIn("折价：2.16元", ai._fix_premium_label(content))

    def test_zero_difference_and_integer_format(self):
        self.assertIn(
            "溢价：0元",
            ai._fix_premium_label("【概况】价格：12.16元；剩余价值：12.16元；折价：0元"),
        )
        self.assertIn(
            "折价：5元",
            ai._fix_premium_label("【概况】售价：7元；剩余价值：12元；溢价：5元"),
        )

    def test_untouched_without_all_fields(self):
        for case in (
            "【概况】售价：40元；剩余价值：12.16元",
            "【概况】商品：某 VPS；售价：40元；折价：27.84元",
            "【概况】售价：40元；剩余价值：12.16美元；折价：27.84元",
            "【行情】售价：40元；剩余价值：12.16元；折价：27.84元",
        ):
            self.assertEqual(ai._fix_premium_label(case), case)


if __name__ == "__main__":
    unittest.main()
