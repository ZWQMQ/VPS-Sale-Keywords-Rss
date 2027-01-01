from __future__ import annotations

import contextlib
import io
import os
import sqlite3
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

try:
    import dotenv  # type: ignore  # noqa: F401
except ModuleNotFoundError:
    # The application declares python-dotenv, while this test remains runnable
    # with the standard-library runtime used by CI smoke checks.
    sys.modules["dotenv"] = types.SimpleNamespace(load_dotenv=lambda: None)

import backup_sqlite


def make_db(path: Path, value: str = "ok") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("create table records(value text)")
        conn.execute("insert into records values (?)", (value,))
        conn.commit()
    finally:
        conn.close()


class BackupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.rss = self.root / "rss.db"
        self.posts = self.root / "posts.db"
        self.backup = self.root / "backups"
        make_db(self.rss)
        make_db(self.posts)
        self.env = patch.dict(
            os.environ,
            {
                "BACKUP_DIR": str(self.backup),
                "BACKUP_RETENTION_DAYS": "7",
                "BACKUP_MIN_FREE_MB": "0",
            },
            clear=False,
        )
        self.env.start()
        self.names = patch.object(
            backup_sqlite,
            "BACKUP_NAMES",
            {"rsshub": self.rss, "posts": self.posts},
        )
        self.names.start()

    def tearDown(self) -> None:
        self.names.stop()
        self.env.stop()
        self.temp.cleanup()

    def test_main_creates_complete_pair_with_secure_permissions(self) -> None:
        self.assertEqual(backup_sqlite.main([]), 0)
        files = sorted(self.backup.glob("*.db"))
        self.assertEqual([p.name.split("-", 1)[0] for p in files], ["posts", "rsshub"])
        if os.name == "posix":
            self.assertTrue(all((p.stat().st_mode & 0o777) == 0o600 for p in files))
        conn = sqlite3.connect(str(files[0]))
        try:
            self.assertEqual(conn.execute("pragma integrity_check").fetchone()[0], "ok")
        finally:
            conn.close()

    def test_missing_database_fails_without_publishing(self) -> None:
        self.posts.unlink()
        with self.assertRaises(FileNotFoundError):
            backup_sqlite.main([])
        self.assertEqual(list(self.backup.glob("*.db")), [])

    def test_pair_validation_failure_removes_published_files(self) -> None:
        original = backup_sqlite._validate_pair
        calls = 0

        def fail_after_staging(paths):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("forced pair failure")
            return original(paths)

        with patch.object(backup_sqlite, "_validate_pair", side_effect=fail_after_staging):
            with self.assertRaisesRegex(RuntimeError, "forced pair failure"):
                backup_sqlite.main([])
        self.assertEqual(list(self.backup.glob("*.db*")), [])

    def test_expiry_cleanup_only_removes_project_backups(self) -> None:
        self.backup.mkdir()
        old = datetime.utcnow() - timedelta(days=30)
        old_stamp = old.strftime("%Y%m%dT%H%M%SZ")
        for name in ("rsshub", "posts"):
            path = self.backup / f"{name}-{old_stamp}.db"
            path.write_bytes(b"old")
            os.utime(path, (old.timestamp(), old.timestamp()))
        unrelated = self.backup / "other.db"
        unrelated.write_bytes(b"keep")

        backup_sqlite.main([])
        self.assertTrue(unrelated.exists())
        self.assertFalse((self.backup / f"rsshub-{old_stamp}.db").exists())
        self.assertFalse((self.backup / f"posts-{old_stamp}.db").exists())
        self.assertEqual(len(list(self.backup.glob("*.db"))), 3)

    def test_verify_restores_newest_pair_in_isolation(self) -> None:
        backup_sqlite.main([])
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(backup_sqlite.main(["--verify"]), 0)
        self.assertIn("verify ok", output.getvalue())

    def test_incomplete_pair_verify_fails(self) -> None:
        self.backup.mkdir()
        (self.backup / "rsshub-20260101T000000Z.db").write_bytes(b"partial")
        with self.assertRaisesRegex(RuntimeError, "no complete backup pair"):
            backup_sqlite.main(["--verify"])

    def test_offsite_copy_is_validated(self) -> None:
        offsite = self.root / "mounted"
        backup_sqlite.main(["--offsite-dir", str(offsite)])
        self.assertEqual(
            {p.name.split("-", 1)[0] for p in offsite.glob("*.db")},
            {"rsshub", "posts"},
        )
        if os.name == "posix":
            self.assertTrue(all((p.stat().st_mode & 0o777) == 0o600 for p in offsite.glob("*.db")))


if __name__ == "__main__":
    unittest.main()
