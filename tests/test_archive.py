from __future__ import annotations

import sqlite3
import sys
import tempfile
import types
import unittest
from datetime import datetime
from pathlib import Path

# config.py 依赖 python-dotenv；测试环境未安装时用空实现顶替
if "dotenv" not in sys.modules:
    dotenv = types.ModuleType("dotenv")
    dotenv.load_dotenv = lambda *args, **kwargs: None
    sys.modules["dotenv"] = dotenv

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import archive  # noqa: E402


class ArchiveTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / "rsshub.db"
        self.archives = self.root / "archive"
        archive.ensure_db(self.db)

    def _insert(self, key: str, ts: str, source: str = "nodeseek", title: str = "title", summary: str = "") -> None:
        conn = sqlite3.connect(self.db)
        try:
            conn.execute(
                """INSERT OR REPLACE INTO feed_items
                   (post_key, source, title, link, summary, published, first_seen, last_seen)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (key, source, title, f"https://example.com/{key}", summary, "", ts, ts),
            )
            conn.commit()
        finally:
            conn.close()

    def _count_hot(self) -> int:
        conn = sqlite3.connect(self.db)
        try:
            return int(conn.execute("SELECT COUNT(*) FROM feed_items").fetchone()[0])
        finally:
            conn.close()

    # ── 保留策略 / 时间范围 ───────────────────────────────

    def test_parse_retention(self) -> None:
        self.assertEqual(archive.parse_retention("7m").months, 7)
        self.assertEqual(archive.parse_retention("3y").months, 36)
        self.assertEqual(archive.parse_retention("180d").days, 180)
        self.assertTrue(archive.parse_retention("forever").forever)
        self.assertTrue(archive.parse_retention("0").forever)
        with self.assertRaises(ValueError):
            archive.parse_retention("7w")

    def test_range_bounds(self) -> None:
        self.assertEqual(
            archive.range_bounds("2026-01", "2026-03"),
            ("2026-01-01T00:00:00", "2026-04-01T00:00:00"),
        )
        self.assertEqual(
            archive.range_bounds("2026-01-15", "2026-01-15"),
            ("2026-01-15T00:00:00", "2026-01-16T00:00:00"),
        )
        self.assertEqual(
            archive.range_bounds("2026-01-01T00:00:00Z", "2026-01-01T12:00:00+08:00"),
            ("2026-01-01T00:00:00", "2026-01-01T04:00:00.000001"),
        )
        with self.assertRaises(ValueError):
            archive.range_bounds("2026-03", "2026-01")

    # ── 归档 ───────────────────────────────────────────────

    def test_archive_pending_moves_rows_by_month(self) -> None:
        self._insert("a", "2025-01-10T00:00:00")
        self._insert("b", "2025-01-20T00:00:00")
        self._insert("c", "2025-03-02T00:00:00")

        result = archive.archive_pending(
            db_path=self.db, archive_dir=self.archives, hot_keep_days=30
        )
        self.assertEqual(result["archived"], 3)
        self.assertEqual(result["months"], {"2025-01": 2, "2025-03": 1})
        self.assertEqual(self._count_hot(), 0)

        # 重复执行是幂等的
        again = archive.archive_pending(
            db_path=self.db, archive_dir=self.archives, hot_keep_days=30
        )
        self.assertEqual(again["archived"], 0)
        self.assertTrue(archive.archive_path(self.archives, "2025-01").exists())
        self.assertTrue((self.archives / "2025" / "01" / "feed_items.db").exists())

    def test_archive_keeps_active_rows_in_hot(self) -> None:
        self._insert("old", "2025-01-01T00:00:00")
        # last_seen 新，表示仍在 feed 里，不应被归档
        conn = sqlite3.connect(self.db)
        conn.execute("UPDATE feed_items SET last_seen = ? WHERE post_key = 'old'", (datetime.utcnow().isoformat(),))
        conn.commit()
        conn.close()

        result = archive.archive_pending(
            db_path=self.db, archive_dir=self.archives, hot_keep_days=30
        )
        self.assertEqual(result["archived"], 0)
        self.assertEqual(self._count_hot(), 1)

    # ── 查询 ───────────────────────────────────────────────

    def test_query_across_months_and_source(self) -> None:
        self._insert("a", "2025-01-10T00:00:00")
        self._insert("b", "2025-01-20T00:00:00", source="v2ex")
        self._insert("c", "2025-03-02T00:00:00")
        archive.archive_pending(db_path=self.db, archive_dir=self.archives, hot_keep_days=30)
        self._insert("d", "2026-12-01T00:00:00")

        jan = archive.query("2025-01", "2025-01", db_path=self.db, archive_dir=self.archives)
        self.assertEqual({r["post_key"] for r in jan}, {"a", "b"})

        q1 = archive.query("2025-01", "2025-03", db_path=self.db, archive_dir=self.archives)
        self.assertEqual({r["post_key"] for r in q1}, {"a", "b", "c"})

        only_v2ex = archive.query(
            "2025-01", "2025-03", source="v2ex", db_path=self.db, archive_dir=self.archives
        )
        self.assertEqual([r["post_key"] for r in only_v2ex], ["b"])

        # 热库当月也能查到
        dec = archive.query("2026-12", "2026-12", db_path=self.db, archive_dir=self.archives)
        self.assertEqual([r["post_key"] for r in dec], ["d"])

    def test_query_without_range_returns_all(self) -> None:
        self._insert("a", "2025-01-10T00:00:00")
        self._insert("b", "2026-12-01T00:00:00")
        archive.archive_pending(db_path=self.db, archive_dir=self.archives, hot_keep_days=30)
        self._insert("c", "2026-12-02T00:00:00")

        rows = archive.query(db_path=self.db, archive_dir=self.archives)
        self.assertEqual({r["post_key"] for r in rows}, {"a", "b", "c"})

    def test_legacy_flat_layout_is_read_and_migrated(self) -> None:
        legacy = archive.legacy_archive_path(self.archives, "2025-01")
        archive.ensure_db(legacy)
        conn = sqlite3.connect(legacy)
        conn.execute(
            "INSERT INTO feed_items VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("old", "nodeseek", "旧布局", "https://e.com/old", "", "",
             "2025-01-10T00:00:00", "2025-01-10T00:00:00"),
        )
        conn.commit()
        conn.close()

        # 读取仍然能找到旧文件
        rows = archive.query("2025-01", "2025-01", db_path=self.db, archive_dir=self.archives)
        self.assertEqual([r["post_key"] for r in rows], ["old"])

        moved = archive.migrate_layout(self.archives)
        self.assertEqual(moved, ["2025-01"])
        self.assertFalse(legacy.exists())
        self.assertTrue(archive.archive_path(self.archives, "2025-01").exists())

        rows = archive.query("2025-01", "2025-01", db_path=self.db, archive_dir=self.archives)
        self.assertEqual([r["post_key"] for r in rows], ["old"])

    def test_query_tokens_filter(self) -> None:
        self._insert("halo", "2025-01-10T00:00:00", title="出 HaloCloud 2c4g")
        self._insert("other", "2025-01-11T00:00:00", title="出 GreenCloud 1c1g")
        archive.archive_pending(db_path=self.db, archive_dir=self.archives, hot_keep_days=30)

        rows = archive.query(
            "2025-01", "2025-01", tokens=["halo"], db_path=self.db, archive_dir=self.archives
        )
        self.assertEqual([r["post_key"] for r in rows], ["halo"])

    def test_query_prefers_hot_duplicate(self) -> None:
        self._insert("dup", "2025-01-10T00:00:00", title="old")
        archive.archive_pending(db_path=self.db, archive_dir=self.archives, hot_keep_days=30)
        self._insert("dup", "2025-01-10T00:00:00", title="new")

        rows = archive.query("2025-01", "2025-01", db_path=self.db, archive_dir=self.archives)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["title"], "new")

    def test_count(self) -> None:
        self._insert("a", "2025-01-10T00:00:00")
        self._insert("b", "2025-01-20T00:00:00")
        archive.archive_pending(db_path=self.db, archive_dir=self.archives, hot_keep_days=30)
        self.assertEqual(
            archive.count("2025-01", "2025-01", db_path=self.db, archive_dir=self.archives), 2
        )

    # ── 过期清理 ───────────────────────────────────────────

    def test_purge_expired_deletes_whole_months(self) -> None:
        for month in ("2025-01", "2025-02", "2025-03", "2025-04"):
            archive.ensure_db(archive.archive_path(self.archives, month))

        deleted = archive.purge_expired(
            self.archives,
            retention=archive.Retention(months=1),
            now=datetime(2025, 4, 15),
        )
        self.assertEqual(deleted, ["2025-01", "2025-02", "2025-03"])
        self.assertTrue(archive.archive_path(self.archives, "2025-04").exists())

    def test_retention_months_keeps_current_plus_previous(self) -> None:
        self.assertEqual(
            archive.retention_cutoff(datetime(2026, 12, 7), archive.Retention(months=7)),
            datetime(2026, 6, 1),
        )
        self.assertEqual(
            archive.retention_cutoff(datetime(2026, 12, 7), archive.Retention(months=36)),
            datetime(2024, 1, 1),
        )

    def test_purge_forever_keeps_all(self) -> None:
        archive.ensure_db(archive.archive_path(self.archives, "2020-01"))
        deleted = archive.purge_expired(
            self.archives,
            retention=archive.Retention(),
            now=datetime(2026, 1, 1),
        )
        self.assertEqual(deleted, [])


if __name__ == "__main__":
    unittest.main()
