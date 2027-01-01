"""回归：推送正文应剔除尾部 YABS / SICK 等长测评内容，同时不误删普通文案。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import monitor  # noqa: E402


SALE_BODY = """📝 历史交易信用参考
此前已顺利出掉多台 OVH 新加坡独服，均走 OVH IE 站内 Push 交割。

补充说明
新加坡 24T 现货，双 512G NVMe 独立系统盘 + 4×6T 机械数据盘。
SYS 系列自带 500 GB 独立远程备份空间，不占本机硬盘。
测评报告
YABS
## ## ## ## ## ## ## ## ## ## ## ## ## ## ## ## ## #
Yet-Another-Bench-Script #
v2026-12-22 #
## ## ## ## ## ## ## ## ## ## ## ## ## ## ## ## ## #
Basic System Information:
Uptime : 0 days, 1 hours, 43 minutes
fio Disk Speed Tests (Mixed R/W 50/50)
iperf3 Network Speed Tests (IPv4):
NQ
💻基本信息
🎬IP质量
🌐网络质量
📍回程路由
NodeQuality链接
curl -sL https://ba.sh/sick | bash
SICK v3.2.0 · Server Info & Check Kit
══════════════════════════════════════════════════."""


class StripBenchmarkReportsTest(unittest.TestCase):
    def test_yabs_and_sick_tail_removed_from_sale_post(self):
        cleaned = monitor.strip_health_reports(SALE_BODY)
        self.assertTrue(cleaned.endswith("SYS 系列自带 500 GB 独立远程备份空间，不占本机硬盘。"))
        self.assertIn("新加坡 24T 现货", cleaned)
        for marker in ("测评报告", "YABS", "Yet-Another", "Basic System Information", "SICK", "💻基本信息"):
            self.assertNotIn(marker, cleaned)

    def test_yabs_without_heading_is_removed(self):
        text = "基础配置：2C4G 30G 硬盘\n1T 流量\n\n\nYet-Another-Bench-Script #\nv2026-12-22\nfio Disk Speed Tests"
        self.assertEqual(monitor.strip_health_reports(text), "基础配置：2C4G 30G 硬盘\n1T 流量")

    def test_sick_only_tail_is_removed(self):
        text = "补充说明：支持 Push 交割\n测评报告\ncurl -sL https://ba.sh/sick | bash\nSICK v3.2.0 · Server Info & Check Kit"
        self.assertEqual(monitor.strip_health_reports(text), "补充说明：支持 Push 交割")

    def test_ordinary_review_wording_is_kept(self):
        text = "这是一个测评报告，整体不错\n价格 100"
        self.assertEqual(monitor.strip_health_reports(text), text)
        self.assertEqual(monitor.strip_health_reports("出 VPS，附 YABS 报告"), "出 VPS，附 YABS 报告")

    def test_heading_without_benchmark_marker_is_kept(self):
        text = "配置介绍\n测评报告\n性能稳定，适合建站"
        self.assertEqual(monitor.strip_health_reports(text), text)

    def test_single_line_long_summary_is_truncated_at_benchmark(self):
        text = "补充说明" + "a" * 300 + " 测评报告 YABS Yet-Another-Bench-Script # fio Disk Speed Tests"
        cleaned = monitor.strip_health_reports(text)
        self.assertEqual(cleaned, "补充说明" + "a" * 300)

    def test_existing_health_report_cleanup_still_works(self):
        text = "正文\n💻基本信息\n网络：正常\nCheck.Place\n" + "=" * 20 + "\n报告链接：https://example.com"
        self.assertEqual(monitor.strip_health_reports(text), "正文")


if __name__ == "__main__":
    unittest.main()
