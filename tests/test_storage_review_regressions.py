import contextlib
import io
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import archive
import config
import migrate_split_db
import storage


@contextlib.contextmanager
def database(path):
    with contextlib.closing(sqlite3.connect(path)) as conn:
        with conn:
            yield conn


class StorageReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='rss-storage-review-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for name, value in {'DATABASE_PATH': str(self.root / 'config.db'),
                            'POSTS_DB_PATH': str(self.root / 'posts.db'),
                            'ARCHIVE_DIR': str(self.root / 'archive')}.items():
            p = patch.object(config, name, value)
            p.start()
            self.addCleanup(p.stop)

    def run_migration(self, *args):
        with patch.object(sys, 'argv', ['migrate_split_db.py', *args]), contextlib.redirect_stdout(io.StringIO()):
            return migrate_split_db.main()

    def test_dry_run_does_not_initialize_or_create_target(self):
        with database(config.DATABASE_PATH) as db:
            db.execute('CREATE TABLE feed_items(post_key TEXT)')
            db.execute("INSERT INTO feed_items VALUES ('old:1')")
        before = Path(config.DATABASE_PATH).read_bytes()
        with patch.object(storage, 'init_db') as init:
            self.assertEqual(self.run_migration(), 0)
            init.assert_not_called()
        self.assertFalse(Path(config.POSTS_DB_PATH).exists())
        self.assertEqual(Path(config.DATABASE_PATH).read_bytes(), before)

    def test_conflicting_notification_id_preserves_old_and_new(self):
        storage.init_db(allow_legacy=True)
        storage.log_notification('new:1', '1', 'new', 'k', 'existing', 'u', '', '')
        with database(config.POSTS_DB_PATH) as new, database(config.DATABASE_PATH) as old:
            ddl = new.execute("SELECT sql FROM sqlite_master WHERE name='notifications'").fetchone()[0]
            old.execute(ddl)
            old.execute("INSERT INTO notifications VALUES (1,'legacy:1','1','legacy','k','must keep','u','','','sent',0,'2026-01-01')")
        self.assertEqual(self.run_migration('--apply'), 1)
        with database(config.DATABASE_PATH) as old:
            self.assertEqual(old.execute('SELECT post_key FROM notifications').fetchall(), [('legacy:1',)])
        with database(config.POSTS_DB_PATH) as new:
            self.assertEqual(new.execute('SELECT post_key FROM notifications').fetchall(), [('new:1',)])

    def test_successful_migration_keeps_identical_rows_and_then_drops_legacy(self):
        storage.init_db(allow_legacy=True)
        storage.log_notification('x:1', '1', 'x', 'k', 'title', 'u', '', '')
        with database(config.POSTS_DB_PATH) as new, database(config.DATABASE_PATH) as old:
            ddl = new.execute("SELECT sql FROM sqlite_master WHERE name='notifications'").fetchone()[0]
            old.execute(ddl)
            row = new.execute('SELECT * FROM notifications').fetchone()
            old.execute('INSERT INTO notifications VALUES(?,?,?,?,?,?,?,?,?,?,?,?)', row)
        self.assertEqual(self.run_migration('--apply', '--keep-old'), 0)
        self.assertEqual(self.run_migration('--apply'), 0)
        with database(config.DATABASE_PATH) as old:
            self.assertFalse(migrate_split_db.table_exists(old, 'notifications'))
        with database(config.POSTS_DB_PATH) as new:
            self.assertEqual(new.execute('SELECT COUNT(*) FROM notifications').fetchone()[0], 1)

    def test_archive_keeps_concurrently_refreshed_version(self):
        storage.init_db()
        with database(config.POSTS_DB_PATH) as db:
            db.execute('INSERT INTO feed_items VALUES(?,?,?,?,?,?,?,?)',
                       ('x:1', 'x', 'old', 'u', '', '', '2025-01-01T00:00:00', '2025-01-01T00:00:00'))
        append = archive._append_to_archive

        def refresh_then_append(directory, month, rows):
            storage.upsert_feed_items([dict(post_key='x:1', source='x', title='new', link='u')])
            append(directory, month, rows)

        with patch.object(archive, '_append_to_archive', side_effect=refresh_then_append):
            result = archive.archive_pending(hot_keep_days=7)
        self.assertEqual(result['archived'], 0)
        with database(config.POSTS_DB_PATH) as db:
            self.assertEqual(db.execute('SELECT title FROM feed_items').fetchall(), [('new',)])

    def test_window_query_does_not_truncate_candidates(self):
        storage.init_db()
        with database(config.POSTS_DB_PATH) as db:
            db.executemany('INSERT INTO notifications(post_key,post_id,source,keyword,title,link,category,author,sent_at) VALUES(?,?,?,?,?,?,?,?,?)',
                           [(str(i), str(i), 'x', 'k', 'title', 'u', '', '', '2026-01-01T00:00:00') for i in range(3001)])
        self.assertEqual(len(storage.notifications_since('2025-12-31')), 3001)


if __name__ == '__main__':
    unittest.main()
