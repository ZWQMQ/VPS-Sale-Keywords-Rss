#!/usr/bin/env python3
"""把旧的单库拆成「配置库 + 帖子库」。

配置库：keywords / blacklist / settings
帖子库：feed_items / seen_posts / notifications

用法：
    python migrate_split_db.py            # 只检查，不修改
    python migrate_split_db.py --apply    # 复制并校验，然后删除旧库里的帖子表
    python migrate_split_db.py --apply --keep-old  # 复制校验，但保留旧表

迁移前请先停掉 rsshub 容器，避免写入竞争。脚本会先把配置库备份到 data/backups。
"""

from __future__ import annotations

import argparse
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

import config
import storage

POST_TABLES = {
    "feed_items": "post_key",
    "seen_posts": "post_key",
    "notifications": "id",
}


def table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
        ).fetchone()
        is not None
    )


def count(conn: sqlite3.Connection, schema: str, table: str) -> int:
    return int(conn.execute(f"SELECT COUNT(*) FROM {schema}.{table}").fetchone()[0])


def main() -> int:
    parser = argparse.ArgumentParser(description="拆分配置库与帖子库")
    parser.add_argument("--apply", action="store_true", help="实际执行复制")
    parser.add_argument("--keep-old", action="store_true", help="保留旧库中的帖子表")
    args = parser.parse_args()

    old_path = Path(config.DATABASE_PATH).resolve()
    new_path = Path(config.POSTS_DB_PATH).resolve()
    if old_path == new_path:
        print("DATABASE_PATH 与 POSTS_DB_PATH 不能相同")
        return 2
    if not old_path.exists():
        print(f"旧库不存在: {old_path}")
        return 2

    # 保证帖子库 schema 存在
    storage.init_db(allow_legacy=True)

    old = sqlite3.connect(str(old_path))
    new = sqlite3.connect(str(new_path))
    try:
        existing = [t for t in POST_TABLES if table_exists(old, t)]
        print(f"旧库: {old_path}")
        print(f"帖子库: {new_path}")
        print(f"待迁移表: {existing or '无（已经是拆分后的结构）'}")

        if not existing:
            for table in POST_TABLES:
                print(f"  {table}: 旧库无此表，跳过")
            return 0

        if not args.apply:
            for table in existing:
                print(f"  {table}: {count(old, 'main', table)} 行（dry-run，未写入）")
            print("加 --apply 执行迁移")
            return 0

        # 停容器后配置库没有写入，仍做一份备份保险
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_dir = old_path.parent / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup = backup_dir / f"{old_path.name}.pre-split-{ts}"
        shutil.copy2(old_path, backup)
        print(f"配置库备份: {backup}")

        new.execute("ATTACH DATABASE ? AS legacy", (str(old_path),))
        try:
            for table in existing:
                cols = [r[1] for r in new.execute(f"PRAGMA legacy.table_info({table})")]
                col_sql = ", ".join(cols)
                placeholders = ", ".join("?" for _ in cols)
                rows = new.execute(f"SELECT {col_sql} FROM legacy.{table}").fetchall()
                new.executemany(
                    f"INSERT OR IGNORE INTO main.{table} ({col_sql}) VALUES ({placeholders})",
                    rows,
                )
                print(f"  {table}: 读取 {len(rows)} 行")
            new.commit()

            ok = True
            for table, key in POST_TABLES.items():
                if table not in existing:
                    continue
                missing = new.execute(
                    f"SELECT COUNT(*) FROM ("
                    f"  SELECT {key} FROM legacy.{table}"
                    f"  EXCEPT SELECT {key} FROM main.{table}"
                    f")"
                ).fetchone()[0]
                old_count = count(new, "legacy", table)
                new_count = count(new, "main", table)
                status = "OK" if missing == 0 else f"缺少 {missing} 行"
                if missing:
                    ok = False
                print(f"  {table}: 旧 {old_count} / 新 {new_count} — {status}")

            if not ok:
                print("校验失败，未删除旧表；请检查后再试")
                return 1

            if args.keep_old:
                print("已保留旧表（--keep-old）")
            else:
                for table in existing:
                    new.execute(f"DROP TABLE legacy.{table}")
                new.commit()
                print("已删除旧库中的帖子表")
        finally:
            new.execute("DETACH DATABASE legacy")

        # 旧表已从配置库删除，压缩配置库（帖子库不在这里 VACUUM）
        old.execute("VACUUM")
        print("配置库 VACUUM 完成")
        return 0
    finally:
        old.close()
        new.close()


if __name__ == "__main__":
    raise SystemExit(main())
