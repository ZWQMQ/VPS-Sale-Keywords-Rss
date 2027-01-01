#!/usr/bin/env python3
"""feed_items 归档维护与范围查询 CLI。

用法：
    python archive_cli.py stats
    python archive_cli.py archive [--vacuum]
    python archive_cli.py purge
    python archive_cli.py query --from 2026-01 --to 2026-03 --source nodeseek --limit 20
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys

import archive
import config


def _mb(size: int) -> str:
    return f"{size / 1024 / 1024:.2f} MB"


def cmd_stats(_args: argparse.Namespace) -> int:
    info = archive.stats()
    hot = info["hot"]
    print(f"热库   {hot['path']}")
    print(f"       {hot['rows']} 行 / {_mb(hot['bytes'])}")
    print(f"归档   {len(info['archives'])} 个月 / {info['archive_rows']} 行 / {_mb(info['archive_bytes'])}")
    for item in info["archives"][:24]:
        print(f"  {item['month']}  {item['rows']:>8} 行  {_mb(item['bytes'])}")
    if len(info["archives"]) > 24:
        print(f"  … 另有 {len(info['archives']) - 24} 个月")
    return 0


def cmd_archive(args: argparse.Namespace) -> int:
    result = archive.archive_pending(
        hot_keep_days=args.hot_keep_days,
        batch_size=args.batch_size,
    )
    print(f"归档 {result['archived']} 条")
    for month, rows in sorted(result["months"].items()):
        print(f"  {month}: {rows}")

    if args.vacuum:
        conn = sqlite3.connect(config.POSTS_DB_PATH)
        try:
            try:
                conn.execute("VACUUM")
            except sqlite3.OperationalError as exc:
                print(f"热库 VACUUM 失败（容器可能正在写库，请先停容器）: {exc}")
                return 1
        finally:
            conn.close()
        print("热库 VACUUM 完成")

    retention = archive.parse_retention(config.ARCHIVE_RETENTION)
    purged = archive.purge_expired(retention=retention)
    print(f"清理过期归档: {purged or '无'}")
    return 0


def cmd_purge(_args: argparse.Namespace) -> int:
    retention = archive.parse_retention(config.ARCHIVE_RETENTION)
    purged = archive.purge_expired(retention=retention)
    print(f"保留策略: {config.ARCHIVE_RETENTION}")
    print(f"删除: {purged or '无'}")
    return 0


def cmd_query(args: argparse.Namespace) -> int:
    tokens = [t for t in (args.tokens or "").split(",") if t.strip()] or None
    rows = archive.query(
        since=args.since,
        until=args.until,
        source=args.source,
        tokens=tokens,
        limit=args.limit,
    )
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0

    total = archive.count(since=args.since, until=args.until, source=args.source)
    print(f"范围 {args.since or '最早'} ~ {args.until or '最新'}：约 {total} 条，显示 {len(rows)} 条")
    for row in rows:
        print(
            f"{(row.get('first_seen') or '')[:16].replace('T', ' ')}  "
            f"[{row.get('source') or ''}] {row.get('title') or ''}\n"
            f"    {row.get('link') or ''}"
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="RSShub 归档维护")
    sub = parser.add_subparsers(dest="command", required=True)

    p_stats = sub.add_parser("stats", help="查看热库与归档体积")
    p_stats.set_defaults(func=cmd_stats)

    p_archive = sub.add_parser("archive", help="立即归档超窗数据")
    p_archive.add_argument("--hot-keep-days", type=int, default=None)
    p_archive.add_argument("--batch-size", type=int, default=None)
    p_archive.add_argument("--vacuum", action="store_true", help="归档后压缩热库")
    p_archive.set_defaults(func=cmd_archive)

    p_purge = sub.add_parser("purge", help="按保留策略删除过期归档")
    p_purge.set_defaults(func=cmd_purge)

    p_query = sub.add_parser("query", help="按时间范围查询")
    p_query.add_argument("--from", dest="since", default=None, help="YYYY-MM 或 YYYY-MM-DD")
    p_query.add_argument("--to", dest="until", default=None)
    p_query.add_argument("--source", default=None)
    p_query.add_argument("--tokens", default=None, help="逗号分隔的标题关键词过滤")
    p_query.add_argument("--limit", type=int, default=50)
    p_query.add_argument("--json", action="store_true")
    p_query.set_defaults(func=cmd_query)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except ValueError as exc:
        print(f"参数错误: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
