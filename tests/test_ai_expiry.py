import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import ai


class FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 10, 4, 0, tzinfo=timezone.utc)


class ExpiryRolloverTests(unittest.TestCase):
    def fix(self, content):
        with patch.object(ai, "datetime", FixedDateTime):
            return ai._fix_premium_label(ai._fix_expiry_rollover(content))

    def test_reported_past_expiry_rolls_to_next_year(self):
        content = (
            "【概况】商品：RackNerd 2023 黑五闪购终极款 VPS，洛杉矶 DC02；售价：150元；"
            "续费价：19.99美元/年（约￥133.53/年）；到期日：推算 2025-11-24；"
            "剩余价值：￥0；溢价：￥150"
        )
        fixed = self.fix(content)
        self.assertIn("2027-11-24", fixed)
        self.assertIn("剩余价值：￥127.68", fixed)
        self.assertIn("溢价：22.32元", fixed)

    def test_future_expiry_untouched(self):
        content = "【概况】售价：150元；续费价：￥133.53/年；到期日：2027-06-01；剩余价值：￥60；溢价：90元"
        self.assertEqual(self.fix(content), content)

    def test_non_annual_plan_untouched(self):
        content = "【概况】售价：150元；续费价：￥10/月；到期日：推算 2025-11-24；剩余价值：￥0；溢价：150元"
        self.assertEqual(self.fix(content), content)

    def test_leap_day_rollover(self):
        content = "【概况】售价：100元；续费价：￥120/年；推算到期日：2024-02-29；剩余价值：￥0；溢价：100元"
        fixed = self.fix(content)
        self.assertIn("2027-02-28", fixed)


if __name__ == "__main__":
    unittest.main()
