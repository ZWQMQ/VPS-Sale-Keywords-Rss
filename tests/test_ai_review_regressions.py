"""Review regressions: pure transformations and deterministic concurrent requests."""
import asyncio
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import ai


class FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 12, 4, tzinfo=timezone.utc)


class AIReviewTests(unittest.TestCase):
    def test_explicit_expired_date_is_not_renewed(self):
        text = "【概况】售价：100元；续费价：￥365/年；到期日：2026-12-01；剩余价值：￥0；溢价：100元"
        with patch.object(ai, "datetime", FixedDateTime):
            self.assertEqual(ai._fix_expiry_rollover(text), text)
            # Even incorrectly labelled model output cannot override a stated date.
            inferred = text.replace("到期日：", "推算到期日：")
            self.assertEqual(ai._fix_expiry_rollover(inferred, {"summary": "到期日：12/01/2026"}), inferred)

    def test_explicit_mdy_date_in_title_is_not_marked_inferred(self):
        text = "【概况】到期日：2026-12-01"
        self.assertEqual(ai._mark_inferred_expiry(text, {"title": "100 出机器 到期日12/01/2026"}), text)

    def test_only_inferred_date_rolls_forward(self):
        text = "【概况】续费价：￥365/年；推算到期日：2026-12-01；剩余价值：￥0"
        with patch.object(ai, "datetime", FixedDateTime):
            fixed = ai._fix_expiry_rollover(text)
        self.assertIn("2027-12-01", fixed)
        self.assertIn("剩余价值：￥354", fixed)

    def test_inferred_leap_day_rolls_forward_safely(self):
        text = "【概况】续费价：￥365/年；推算到期日：2024-02-29；剩余价值：￥0"
        with patch.object(ai, "datetime", FixedDateTime):
            self.assertIn("2027-02-28", ai._fix_expiry_rollover(text))

    def test_title_number_with_currency_or_spec_is_not_rmb_price(self):
        text = "【概况】售价：￥700；剩余价值：￥600；溢价：100元"
        for title in ("100 USD 出机器", "100美元出机器", "100 EUR 出机器", "100o 出机器", "100G VPS 出售", "100Mbps 机器", "100 Mbps 机器", "100 HKD 出机器", "100 天 VPS", "100.50 出机器", "100,000 出机器", "2023 rn闪购"):
            with self.subTest(title=title):
                self.assertEqual(ai._fix_sale_price_from_title(text, title), text)

    def test_price_replacement_preserves_comma_separated_fields(self):
        text = "【概况】售价：￥700，续费价：￥365/年，到期日：2027-01-01，剩余价值：20元。\n【行情】未查到"
        fixed = ai._fix_sale_price_from_title(text, "100 出机器")
        self.assertEqual(fixed, text.replace("售价：￥700", "售价：100元"))

    def test_existing_conversion_and_duplicate_price_are_replaced(self):
        text = "【概况】出售价：$10.29/年（￥68.84）；续费价：￥68.84/年；售价：68.84元；剩余价值：20元"
        fixed = ai._fix_sale_price_from_title(text, "[出] 35 racknerd")
        self.assertEqual(fixed.count("售价：35元"), 1)
        self.assertIn("续费价：￥68.84/年", fixed)
        self.assertIn("剩余价值：20元", fixed)
        self.assertNotIn("68.84元", fixed)


class RecoveryGenerationTests(unittest.IsolatedAsyncioTestCase):
    async def test_stale_probe_cannot_override_new_backup_generation(self):
        started, release = asyncio.Event(), asyncio.Event()

        async def invoke(post, history, provider):
            if post.get("summary") == "主备模型恢复探测":
                started.set()
                await release.wait()
                return "【概况】旧探测成功"
            if provider == "primary":
                raise ai.AIAnalysisError("新请求主模型失败")
            return "【概况】备用成功"

        with patch.object(ai, "_active_provider", "backup"), patch.object(ai, "_switch_generation", 0), patch.object(ai, "_switch_lock", asyncio.Lock()), patch.object(ai, "is_enabled", return_value=True), patch.object(ai, "backup_configured", return_value=True), patch.object(ai, "_analyze_provider", side_effect=invoke), patch.object(ai.storage, "add_ai_switch_event"):
            probe = asyncio.create_task(ai.check_primary_recovery())
            try:
                await asyncio.wait_for(started.wait(), 1)
                await ai._switch("primary", "并发请求恢复")
                self.assertEqual(await ai.analyze({"title": "新请求"}), "【概况】备用成功")
                self.assertEqual(ai.active_provider(), "backup")
                release.set()
                self.assertFalse(await asyncio.wait_for(probe, 1))
                self.assertEqual(ai.active_provider(), "backup")
            finally:
                release.set()
                if not probe.done():
                    probe.cancel()
                    await asyncio.gather(probe, return_exceptions=True)

    async def test_current_probe_can_recover(self):
        with patch.object(ai, "_active_provider", "backup"), patch.object(ai, "_switch_generation", 0), patch.object(ai, "_switch_lock", asyncio.Lock()), patch.object(ai, "is_enabled", return_value=True), patch.object(ai, "_analyze_provider", new=AsyncMock(return_value="【概况】正常")), patch.object(ai.storage, "add_ai_switch_event"):
            self.assertTrue(await ai.check_primary_recovery())
            self.assertEqual(ai.active_provider(), "primary")
