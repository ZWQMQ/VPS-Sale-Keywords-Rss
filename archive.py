"""feed_items 按月归档与按时间范围查询。

热库（data/posts.db）只保留最近仍在 feed 里的条目：
`last_seen` 超过 `FEED_HOT_KEEP_DAYS` 的条目，按 `first_seen` 所在月份
写入 `data/archive/YYYY/MM/feed_items.db`，然后从热库删除。

查询时按时间范围打开对应的月份文件，与热库结果合并、按 `post_key` 去重。
归档文件只读打开，互不影响；单个月份文件损坏不会拖垮其它月份。

时间统一使用 UTC 的 ISO 字符串（与现有 storage 保持一致）。
"""

from __future__ import annotations

import calendar
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, Optional

import config

FIELDS = (
    "post_key",
    "source",
    "title",
    "link",
    "summary",
    "published",
    "first_seen",
    "last_seen",
)

# 归档文件和热库使用同一张表结构，便于合并查询
DDL = """
CREATE TABLE IF NOT EXISTS feed_items (
    post_key   TEXT PRIMARY KEY,
    source     TEXT NOT NULL,
    title      TEXT NOT NULL,
    link       TEXT NOT NULL,
    summary    TEXT,
    published  TEXT,
    first_seen TEXT NOT NULL,
    last_seen  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_feed_items_first_seen ON feed_items(first_seen);
CREATE INDEX IF NOT EXISTS idx_feed_items_source_first_seen ON feed_items(source, first_seen);
"""

_MONTH_RE = re.compile(r"^\d{4}-\d{2}$")
_RETENTION_RE = re.compile(
    r"^(\d+)\s*(d|day|days|m|mo|mon|month|months|y|yr|year|years)$",
    re.IGNORECASE,
)


# ── 时间工具 ──────────────────────────────────────────────

def _utcnow() -> datetime:
    return datetime.utcnow()


def add_months(dt: datetime, months: int) -> datetime:
    total = dt.year * 12 + (dt.month - 1) + months
    year, month0 = divmod(total, 12)
    month = month0 + 1
    day = min(dt.day, calendar.monthrange(year, month)[1])
    return dt.replace(year=year, month=month, day=day)


def month_start(month: str) -> datetime:
    if not _MONTH_RE.match(month):
        raise ValueError(f"月份格式应为 YYYY-MM: {month!r}")
    return datetime.strptime(month, "%Y-%m")


def month_end(month: str) -> datetime:
    """返回该月结束后的下月 1 日 00:00（左闭右开）。"""
    return add_months(month_start(month), 1)


def month_of(iso_value: str) -> Optional[str]:
    """从 ISO 时间串取月份；非法值返回 None（这类行不归档，避免丢数据）。"""
    if not iso_value or len(iso_value) < 7:
        return None
    month = iso_value[:7]
    return month if _MONTH_RE.match(month) else None


def _parse_iso(value: str) -> datetime:
    """解析 ISO 时间；带时区的统一转成 naive UTC（与数据库存储一致）。"""
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _normalize_start(value: Optional[str], default: str) -> str:
    if not value:
        return default
    value = value.strip()
    if _MONTH_RE.match(value):
        month_start(value)  # 校验
        return f"{value}-01T00:00:00"
    if len(value) == 10:
        datetime.strptime(value, "%Y-%m-%d")
        return f"{value}T00:00:00"
    return _parse_iso(value).isoformat()


def _normalize_end(value: Optional[str], default: str) -> str:
    """把用户给的“止”转换成右开区间。"""
    if not value:
        return default
    value = value.strip()
    if _MONTH_RE.match(value):
        return month_end(value).isoformat()
    if len(value) == 10:
        day = datetime.strptime(value, "%Y-%m-%d")
        return (day + timedelta(days=1)).isoformat()
    return (_parse_iso(value) + timedelta(microseconds=1)).isoformat()


def range_bounds(since: Optional[str], until: Optional[str]) -> tuple[str, str]:
    """返回 [start, end) 的 ISO 字符串；支持 YYYY-MM / YYYY-MM-DD / ISO。"""
    start = _normalize_start(since, "0001-01-01T00:00:00")
    end = _normalize_end(until, "9999-12-31T23:59:59")
    if start >= end:
        raise ValueError(f"起始时间必须早于结束时间: {since!r} ~ {until!r}")
    return start, end


# ── 保留策略 ──────────────────────────────────────────────

@dataclass(frozen=True)
class Retention:
    """归档保留策略。months/days 同时为空表示永久保留。"""

    months: Optional[int] = None
    days: Optional[int] = None
    raw: str = "forever"

    @property
    def forever(self) -> bool:
        return self.months is None and self.days is None


def parse_retention(raw: str) -> Retention:
    """解析 7m / 3y / 180d / forever。0 也视为永久。"""
    text = (raw or "").strip().lower()
    if text in ("", "forever", "keep", "all", "none", "0"):
        return Retention(raw=text or "forever")

    match = _RETENTION_RE.match(text)
    if not match:
        raise ValueError(
            f"ARCHIVE_RETENTION 格式错误: {raw!r}（支持 7m / 3y / 180d / forever）"
        )
    amount = int(match.group(1))
    unit = match.group(2).lower()
    if amount == 0:
        return Retention(raw=text)
    if unit.startswith("d"):
        return Retention(days=amount, raw=text)
    if unit.startswith("y"):
        return Retention(months=amount * 12, raw=text)
    return Retention(months=amount, raw=text)


def retention_cutoff(now: datetime, retention: Retention) -> Optional[datetime]:
    if retention.forever:
        return None
    if retention.months is not None:
        # “7m” = 当前月 + 前 6 个月，共 7 个月份文件；整月删除
        months = max(1, retention.months)
        anchor = add_months(now, -(months - 1))
        return datetime(anchor.year, anchor.month, 1)
    assert retention.days is not None
    return now - timedelta(days=retention.days)


# ── SQLite 连接 ───────────────────────────────────────────

def _connect(path: Path, readonly: bool = False) -> sqlite3.Connection:
    if readonly:
        uri = f"{path.resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=10)
    else:
        conn = sqlite3.connect(str(path), timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_db(path: Path | str) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(DDL)
        conn.commit()
    finally:
        conn.close()
    return path


def archive_path(archive_dir: Path | str, month: str) -> Path:
    """新布局：archive/YYYY/MM/feed_items.db，按年/月分文件夹。"""
    month_start(month)  # 校验
    year, mon = month.split("-")
    return Path(archive_dir) / year / mon / "feed_items.db"


def legacy_archive_path(archive_dir: Path | str, month: str) -> Path:
    """旧布局：archive/feed_items_YYYY-MM.db（仅用于兼容/迁移）。"""
    month_start(month)  # 校验
    return Path(archive_dir) / f"feed_items_{month}.db"


def archive_file(archive_dir: Path | str, month: str) -> Path:
    """读取时优先新布局，找不到再回退旧布局；写入始终用新布局。"""
    new = archive_path(archive_dir, month)
    if new.exists():
        return new
    old = legacy_archive_path(archive_dir, month)
    return old if old.exists() else new


# ── 归档写入 ──────────────────────────────────────────────

def _append_to_archive(archive_dir: Path | str, month: str, rows: list[tuple]) -> None:
    _promote_legacy(archive_dir, month)
    path = archive_path(archive_dir, month)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        conn.executescript(DDL)
        conn.executemany(
            f"INSERT OR REPLACE INTO feed_items ({', '.join(FIELDS)}) "
            f"VALUES ({', '.join('?' for _ in FIELDS)})",
            rows,
        )
        conn.commit()
    finally:
        conn.close()


def _promote_legacy(archive_dir: Path | str, month: str) -> None:
    """把旧的平铺文件搬到 YYYY/MM/；两边都存在时合并后删除旧文件。"""
    old = legacy_archive_path(archive_dir, month)
    if not old.exists():
        return
    new = archive_path(archive_dir, month)
    new.parent.mkdir(parents=True, exist_ok=True)
    if not new.exists():
        old.replace(new)
        return

    conn = sqlite3.connect(str(new), timeout=10)
    try:
        conn.executescript(DDL)
        conn.execute("ATTACH DATABASE ? AS legacy", (str(old),))
        conn.execute(
            "INSERT OR REPLACE INTO main.feed_items SELECT * FROM legacy.feed_items"
        )
        conn.commit()
        conn.execute("DETACH DATABASE legacy")
    finally:
        conn.close()
    old.unlink(missing_ok=True)


def migrate_layout(archive_dir: Path | str | None = None) -> list[str]:
    """把所有旧的平铺归档文件迁移到年/月文件夹，返回迁移的月份。"""
    directory = Path(archive_dir or config.ARCHIVE_DIR)
    moved = []
    for month in _archive_months(directory):
        if legacy_archive_path(directory, month).exists():
            _promote_legacy(directory, month)
            moved.append(month)
    return moved


def archive_pending(
    db_path: Path | str | None = None,
    archive_dir: Path | str | None = None,
    hot_keep_days: int | None = None,
    batch_size: int | None = None,
) -> dict:
    """把热库里 last_seen 超窗的条目搬进按月归档。

    先写归档、再删热库；中途失败最多产生重复（查询时按 post_key 去重），不会丢数据。
    返回 {"archived": 总数, "months": {"YYYY-MM": 条数}}。
    """
    db_path = Path(db_path or config.POSTS_DB_PATH)
    archive_dir = Path(archive_dir or config.ARCHIVE_DIR)
    migrate_layout(archive_dir)
    hot_keep_days = config.FEED_HOT_KEEP_DAYS if hot_keep_days is None else hot_keep_days
    batch_size = max(1, batch_size or config.ARCHIVE_BATCH_SIZE)

    if not db_path.exists():
        return {"archived": 0, "months": {}}

    cutoff = (_utcnow() - timedelta(days=hot_keep_days)).isoformat()
    archived = 0
    per_month: dict[str, int] = {}

    conn = sqlite3.connect(str(db_path), timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        has_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'feed_items'"
        ).fetchone()
        if not has_table:
            return {"archived": 0, "months": {}}

        # 只取 first_seen 合法的行；非法时间的行留在热库，避免写进 unknown 月份
        while True:
            rows = conn.execute(
                f"""SELECT {', '.join(FIELDS)} FROM feed_items
                    WHERE last_seen < ?
                      AND first_seen GLOB '????-??-*'
                    ORDER BY first_seen
                    LIMIT ?""",
                (cutoff, batch_size),
            ).fetchall()
            if not rows:
                break

            buckets: dict[str, list[tuple]] = {}
            keys: list[str] = []
            for row in rows:
                month = month_of(row["first_seen"])
                if not month:
                    continue
                buckets.setdefault(month, []).append(tuple(row[f] for f in FIELDS))
                keys.append(row["post_key"])

            if not keys:
                break

            for month, month_rows in buckets.items():
                _append_to_archive(archive_dir, month, month_rows)

            # 只删除读取时的同一版本。独立归档进程运行期间，轮询可能
            # 已刷新标题/last_seen；保留新版本，避免删掉刚重新活跃的帖子。
            unchanged = " AND ".join(f"{field} IS ?" for field in FIELDS)
            deleted = 0
            for month, month_rows in buckets.items():
                cur = conn.executemany(
                    f"DELETE FROM feed_items WHERE {unchanged}", month_rows,
                )
                deleted += cur.rowcount
                per_month[month] = per_month.get(month, 0) + cur.rowcount
            conn.commit()

            archived += deleted
            if len(rows) < batch_size:
                break
    finally:
        conn.close()

    return {"archived": archived, "months": per_month}


# ── 查询 ─────────────────────────────────────────────────

def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _select(
    path: Path,
    start: str,
    end: str,
    source: Optional[str],
    tokens: Optional[Iterable[str]],
    limit: int,
) -> list[dict]:
    if not path.exists():
        return []

    sql = f"""SELECT {', '.join(FIELDS)} FROM feed_items
              WHERE first_seen >= ? AND first_seen < ?"""
    params: list = [start, end]

    if source:
        sql += " AND source = ?"
        params.append(source)

    token_list = [t.strip().lower() for t in (tokens or []) if t and t.strip()]
    if token_list:
        clauses = []
        for _ in token_list:
            clauses.append("(lower(title) LIKE ? ESCAPE '\\' OR lower(summary) LIKE ? ESCAPE '\\')")
        sql += " AND (" + " OR ".join(clauses) + ")"
        for token in token_list:
            pattern = f"%{_escape_like(token)}%"
            params.extend([pattern, pattern])

    sql += " ORDER BY first_seen DESC LIMIT ?"
    params.append(limit)

    conn = _connect(path, readonly=True)
    try:
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


def _archive_months(archive_dir: Path | str) -> list[str]:
    directory = Path(archive_dir)
    if not directory.is_dir():
        return []
    months: set[str] = set()
    for path in directory.glob("feed_items_????-??.db"):
        month = path.stem.replace("feed_items_", "")
        if _MONTH_RE.match(month):
            months.add(month)
    for path in directory.glob("????/??/feed_items.db"):
        month = f"{path.parent.parent.name}-{path.parent.name}"
        if _MONTH_RE.match(month):
            months.add(month)
    return sorted(months)


def query(
    since: Optional[str] = None,
    until: Optional[str] = None,
    source: Optional[str] = None,
    tokens: Optional[Iterable[str]] = None,
    limit: int = 100,
    db_path: Path | str | None = None,
    archive_dir: Path | str | None = None,
    include_archives: bool = True,
) -> list[dict]:
    """按时间范围查询热库 + 归档，按 post_key 去重（热库优先），时间倒序。"""
    db_path = Path(db_path or config.POSTS_DB_PATH)
    archive_dir = Path(archive_dir or config.ARCHIVE_DIR)
    migrate_layout(archive_dir)
    start, end = range_bounds(since, until)
    limit = max(1, limit)

    # 热库先查，重复时保留热库版本（last_seen 更新）
    merged: dict[str, dict] = {}
    for row in _select(db_path, start, end, source, tokens, limit):
        merged.setdefault(row["post_key"], row)

    for month in sorted(_archive_months(archive_dir), reverse=True) if include_archives else []:
        m_start = month_start(month)
        m_end = month_end(month)
        if m_end <= _parse_iso(start) or m_start >= _parse_iso(end):
            continue
        for row in _select(archive_file(archive_dir, month), start, end, source, tokens, limit):
            merged.setdefault(row["post_key"], row)

    rows = sorted(merged.values(), key=lambda r: r["first_seen"], reverse=True)
    return rows[:limit]


def count(
    since: Optional[str] = None,
    until: Optional[str] = None,
    source: Optional[str] = None,
    db_path: Path | str | None = None,
    archive_dir: Path | str | None = None,
) -> int:
    """范围内条数（跨库按行相加；重复归档的帖子可能被计两次）。"""
    db_path = Path(db_path or config.POSTS_DB_PATH)
    archive_dir = Path(archive_dir or config.ARCHIVE_DIR)
    migrate_layout(archive_dir)
    start, end = range_bounds(since, until)

    total = 0
    paths = [db_path] + [archive_file(archive_dir, m) for m in _archive_months(archive_dir)]
    for path in paths:
        if not path.exists():
            continue
        sql = "SELECT COUNT(*) AS n FROM feed_items WHERE first_seen >= ? AND first_seen < ?"
        params: list = [start, end]
        if source:
            sql += " AND source = ?"
            params.append(source)
        conn = _connect(path, readonly=True)
        try:
            total += int(conn.execute(sql, params).fetchone()["n"])
        finally:
            conn.close()
    return total


# ── 过期清理 / 统计 ──────────────────────────────────────

def purge_expired(
    archive_dir: Path | str | None = None,
    retention: Retention | None = None,
    now: datetime | None = None,
) -> list[str]:
    """删除整月都早于保留线的归档文件；边界月份保留。"""
    archive_dir = Path(archive_dir or config.ARCHIVE_DIR)
    retention = retention or parse_retention(config.ARCHIVE_RETENTION)
    cutoff = retention_cutoff(now or _utcnow(), retention)
    if cutoff is None:
        return []

    deleted = []
    for month in _archive_months(archive_dir):
        if month_end(month) <= cutoff:
            archive_file(archive_dir, month).unlink(missing_ok=True)
            legacy_archive_path(archive_dir, month).unlink(missing_ok=True)
            deleted.append(month)
    return deleted


def stats(
    db_path: Path | str | None = None,
    archive_dir: Path | str | None = None,
) -> dict:
    """返回热库/归档的体积与行数，供 /status 或 CLI 使用。"""
    db_path = Path(db_path or config.POSTS_DB_PATH)
    archive_dir = Path(archive_dir or config.ARCHIVE_DIR)
    migrate_layout(archive_dir)

    def _one(path: Path) -> dict:
        info = {"path": str(path), "exists": path.exists(), "bytes": 0, "rows": 0}
        if not path.exists():
            return info
        info["bytes"] = path.stat().st_size
        conn = _connect(path, readonly=True)
        try:
            info["rows"] = int(conn.execute("SELECT COUNT(*) AS n FROM feed_items").fetchone()["n"])
        finally:
            conn.close()
        return info

    archives = [
        {"month": month, **_one(archive_file(archive_dir, month))}
        for month in sorted(_archive_months(archive_dir), reverse=True)
    ]
    return {
        "hot": _one(db_path),
        "archives": archives,
        "archive_bytes": sum(a["bytes"] for a in archives),
        "archive_rows": sum(a["rows"] for a in archives),
    }
