"""在线备份 RSSHUB 的 SQLite 数据库。

备份按 rsshub/posts 成对生成。临时文件和完整性校验全部通过后才发布，
避免生产目录出现半套备份。
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import config

BACKUP_NAMES = {"rsshub": Path(config.DATABASE_PATH), "posts": Path(config.POSTS_DB_PATH)}
BACKUP_PATTERN = re.compile(r"^(rsshub|posts)-(?P<stamp>\d{8}T\d{6}Z)\.db$")
DEFAULT_RETENTION_DAYS = 7
DEFAULT_MIN_FREE_MB = 100


def _secure_mode(path: Path, mode: int) -> None:
    """Apply restrictive permissions where the platform supports them."""
    try:
        path.chmod(mode)
    except (OSError, NotImplementedError):
        pass


def _ensure_backup_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    _secure_mode(path, 0o700)


def _integrity_check(path: Path) -> None:
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        result = conn.execute("PRAGMA integrity_check").fetchone()
    finally:
        conn.close()
    if not result or result[0] != "ok":
        raise RuntimeError(f"backup integrity_check failed: {path}: {result[0] if result else 'no result'}")


def backup_one(source: Path, target: Path) -> None:
    """Create one SQLite backup at target, using an unpublished temporary file."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.unlink(missing_ok=True)
    src = sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True, timeout=30)
    dst = sqlite3.connect(str(tmp), timeout=30)
    try:
        with dst:
            src.backup(dst)
    finally:
        src.close()
        dst.close()
    _secure_mode(tmp, 0o600)
    os.replace(tmp, target)
    _secure_mode(target, 0o600)


def _required_free_bytes(remaining: int, min_free_mb: int) -> int:
    return min_free_mb * 1024 * 1024 + remaining


def _check_space(directory: Path, sources: list[Path], min_free_mb: int) -> None:
    usage = shutil.disk_usage(directory)
    # Each source needs a temporary copy. Keep the configured reserve for the
    # 1 GB production host and account for both databases in the same batch.
    needed = sum(path.stat().st_size for path in sources) + 1024 * 1024
    required = _required_free_bytes(needed, min_free_mb)
    if usage.free < required:
        raise RuntimeError(
            f"insufficient free space in {directory}: {usage.free} bytes free, "
            f"{required} required"
        )


def _validate_pair(paths: dict[str, Path]) -> None:
    if set(paths) != set(BACKUP_NAMES):
        raise RuntimeError("backup pair is incomplete")
    for name, path in paths.items():
        if not path.is_file() or path.stat().st_size == 0:
            raise RuntimeError(f"backup pair is incomplete: {name}: {path}")
        _integrity_check(path)


def _copy_offsite(paths: dict[str, Path], offsite_dir: Path) -> None:
    _ensure_backup_dir(offsite_dir)
    copied: dict[str, Path] = {}
    try:
        for name, source in paths.items():
            target = offsite_dir / source.name
            tmp = target.with_name(target.name + ".tmp")
            shutil.copy2(source, tmp)
            _secure_mode(tmp, 0o600)
            os.replace(tmp, target)
            _secure_mode(target, 0o600)
            copied[name] = target
        _validate_pair(copied)
    except Exception:
        for path in copied.values():
            path.unlink(missing_ok=True)
        raise


def _matching_backups(backup_dir: Path) -> dict[str, dict[str, Path]]:
    batches: dict[str, dict[str, Path]] = {}
    for path in backup_dir.iterdir():
        if not path.is_file():
            continue
        match = BACKUP_PATTERN.match(path.name)
        if match:
            batches.setdefault(match.group("stamp"), {})[match.group(1)] = path
    return batches


def verify_backups(backup_dir: Path) -> int:
    """Restore the newest complete pair into an isolated temporary directory."""
    batches = _matching_backups(backup_dir)
    complete = [(stamp, pair) for stamp, pair in batches.items() if set(pair) == set(BACKUP_NAMES)]
    if not complete:
        raise RuntimeError(f"no complete backup pair found in {backup_dir}")
    stamp, pair = max(complete, key=lambda item: item[0])
    with tempfile.TemporaryDirectory(prefix="rsshub-backup-verify-") as isolated:
        restored: dict[str, Path] = {}
        for name, source in pair.items():
            target = Path(isolated) / f"{name}.db"
            src = sqlite3.connect(str(source), timeout=30)
            dst = sqlite3.connect(str(target), timeout=30)
            try:
                with dst:
                    src.backup(dst)
            finally:
                src.close()
                dst.close()
            restored[name] = target
        _validate_pair(restored)
    print(f"verify ok: {backup_dir} pair {stamp} restored in isolation")
    return 0


def _cleanup_expired(backup_dir: Path, retention_days: int) -> None:
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=retention_days)
    for path in backup_dir.iterdir():
        match = BACKUP_PATTERN.match(path.name)
        if not match or not path.is_file():
            continue
        try:
            expired = datetime.strptime(match.group("stamp"), "%Y%m%dT%H%M%SZ") < cutoff
        except ValueError:
            expired = False
        if expired:
            path.unlink()
            print(f"removed old backup: {path}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="restore newest pair into an isolated temporary directory")
    parser.add_argument("--offsite-dir", type=Path, help="explicit mounted directory for a validated secondary copy")
    args = parser.parse_args(argv)

    backup_dir = Path(os.getenv("BACKUP_DIR", "data/backups"))
    retention_days = max(1, int(os.getenv("BACKUP_RETENTION_DAYS", str(DEFAULT_RETENTION_DAYS))))
    min_free_mb = max(0, int(os.getenv("BACKUP_MIN_FREE_MB", str(DEFAULT_MIN_FREE_MB))))
    _ensure_backup_dir(backup_dir)
    if args.verify:
        return verify_backups(backup_dir)

    sources = list(BACKUP_NAMES.values())
    missing = [path for path in sources if not path.is_file()]
    if missing:
        raise FileNotFoundError("missing database: " + ", ".join(str(path) for path in missing))
    _check_space(backup_dir, sources, min_free_mb)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    if stamp in _matching_backups(backup_dir):
        raise FileExistsError('Duplicate backup timestamp')
    staged: dict[str, Path] = {}
    published: dict[str, Path] = {}
    try:
        for name, source in BACKUP_NAMES.items():
            target = backup_dir / f"{name}-{stamp}.db"
            tmp_target = target.with_name(target.name + ".stage")
            backup_one(source, tmp_target)
            staged[name] = tmp_target
        _validate_pair(staged)
        for name, stage in staged.items():
            target = backup_dir / f"{name}-{stamp}.db"
            os.replace(stage, target)
            _secure_mode(target, 0o600)
            published[name] = target
        _validate_pair(published)
        for path in published.values():
            print(f"backup ok: {path} ({path.stat().st_size} bytes)")
    except Exception:
        for path in staged.values():
            path.unlink(missing_ok=True)
        for path in published.values():
            path.unlink(missing_ok=True)
        raise
    _cleanup_expired(backup_dir, retention_days)
    if args.offsite_dir:
        if args.offsite_dir.resolve() == backup_dir.resolve():
            raise ValueError('Secondary directory must be distinct')
        _copy_offsite(published, args.offsite_dir)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"backup failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
