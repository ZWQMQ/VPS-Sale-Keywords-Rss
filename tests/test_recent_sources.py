import unittest
from unittest.mock import patch

import ai


class RecentSourcesTest(unittest.TestCase):
    @patch.object(ai, "_today", return_value="2026-12-30")
    def test_independent_limits_and_dates(self, _):
        lines = ["旧 https://a/u", "2026-01-01 https://a/1", "2026年12月3日 https://a/3",
                 "2026/12/4 https://a/4", "2026-12-02 https://a/2", "2026-12-01 https://a/4"]
        body = "\n".join(lines)
        expected = "\n".join(lines[i] for i in [3, 2, 4])
        self.assertEqual(ai._layout_market("【概况】A\n【行情】" + body + "\n【评测】" + body),
                         "【概况】A\n\n【行情】" + expected + "\n\n【评测】" + expected)

    def test_review_only_and_repeated_headers(self):
        result = ai._layout_market("【评测】a https://a/1；b https://a/2\n【评测】c https://a/3\nd https://a/4")
        self.assertEqual(result, "【评测】a https://a/1\nb https://a/2\nc https://a/3")
        self.assertEqual(ai._layout_market("【行情】未查到"), "【行情】未查到")
