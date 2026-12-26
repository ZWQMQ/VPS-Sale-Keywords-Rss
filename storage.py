"""SQLite 存储：配置库（关键词/黑名单/设置）+ 帖子库（feed_items/seen/notifications）。

两个库分开是因为写入特征不同：
- 配置库很小，命令触发写入，适合频繁备份；
- 帖子库持续增长，单独归档/清理/迁移，不拖累配置读写。

通过 `DATABASE_PATH`（配置）和 `POSTS_DB_PATH`（帖子）配置。
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

import archive
import config


@contextmanager
def _conn():
    """配置库连接：关键词、黑名单、运行设置。"""
    conn = sqlite3.connect(config.DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=10000")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def _posts_conn():
    """帖子库连接：feed_items、seen_posts、notifications。"""
    conn = sqlite3.connect(config.POSTS_DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=15000")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(allow_legacy: bool = False) -> None:
    if Path(config.DATABASE_PATH).resolve() == Path(config.POSTS_DB_PATH).resolve():
        raise ValueError("DATABASE_PATH 与 POSTS_DB_PATH 不能是同一个文件")

    Path(config.DATABASE_PATH).parent.mkdir(parents=True, exist_ok=True)
    Path(config.POSTS_DB_PATH).parent.mkdir(parents=True, exist_ok=True)

    with _conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS keywords (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                keyword    TEXT NOT NULL,
                source     TEXT,          -- NULL = 所有源
                category   TEXT,          -- NULL = 所有版块
                match_mode TEXT NOT NULL DEFAULT 'substring',
                enabled    INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                UNIQUE(keyword, source, category)
            );

            CREATE TABLE IF NOT EXISTS blacklist (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                keyword    TEXT NOT NULL,
                source     TEXT,          -- NULL = 所有源
                match_mode TEXT NOT NULL DEFAULT 'substring',
                enabled    INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                UNIQUE(keyword, source)
            );

            CREATE TABLE IF NOT EXISTS settings (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        conn.commit()

    with _posts_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS seen_posts (
                post_key TEXT PRIMARY KEY,   -- "<source>:<post_id>"
                seen_at  TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS notifications (
                id       INTEGER PRIMARY KEY AUTOINCREMENT,
                post_key TEXT NOT NULL,
                post_id  TEXT NOT NULL,
                source   TEXT NOT NULL,
                keyword  TEXT NOT NULL,
                title    TEXT NOT NULL,
                link     TEXT NOT NULL,
                category TEXT NOT NULL,
                author   TEXT NOT NULL,
                status   TEXT NOT NULL DEFAULT 'sent',
                ai_used  INTEGER NOT NULL DEFAULT 0,
                sent_at  TEXT NOT NULL
            );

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

            CREATE INDEX IF NOT EXISTS idx_feed_items_last_seen ON feed_items(last_seen);
            CREATE INDEX IF NOT EXISTS idx_feed_items_first_seen ON feed_items(first_seen);
            CREATE INDEX IF NOT EXISTS idx_seen_posts_seen_at ON seen_posts(seen_at);
            CREATE INDEX IF NOT EXISTS idx_notifications_sent_at ON notifications(sent_at);
            CREATE INDEX IF NOT EXISTS idx_notifications_post_key ON notifications(post_key);
            """
        )
        conn.commit()

    # WAL：读写不互斥，避免 15s 轮询写入与归档/范围查询抢整库锁
    for path in (config.DATABASE_PATH, config.POSTS_DB_PATH):
        try:
            with closing(sqlite3.connect(path)) as conn:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.commit()
        except sqlite3.DatabaseError:
            pass

    # 防止升级后忘记迁移：旧单库还有帖子表、而新帖子库还是空的
    with _conn() as conn:
        legacy = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'feed_items'"
        ).fetchone()
    if legacy and not allow_legacy:
        with _posts_conn() as conn:
            posts_rows = int(conn.execute("SELECT COUNT(*) FROM feed_items").fetchone()[0])
        if posts_rows == 0:
            raise RuntimeError(
                "检测到旧单库结构（rsshub.db 里还有 feed_items），但 posts.db 为空。"
                "请先停容器并运行：python migrate_split_db.py --apply"
            )


# ── Keywords（配置库） ────────────────────────────────────

def add_keyword(
    keyword: str,
    source: Optional[str] = None,
    category: Optional[str] = None,
    match_mode: str = "substring",
) -> bool:
    from monitor import validate_rule
    validate_rule(keyword, match_mode)
    with _conn() as conn:
        existing = conn.execute(
            """SELECT 1 FROM keywords
               WHERE keyword = ? COLLATE NOCASE
                 AND (source IS ? OR source = ?)
                 AND (category IS ? OR category = ?)""",
            (keyword, source, source, category, category),
        ).fetchone()
        if existing:
            return False
        try:
            conn.execute(
                """INSERT INTO keywords
                   (keyword, source, category, match_mode, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (keyword, source, category, match_mode, datetime.utcnow().isoformat()),
            )
            conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False


def remove_keyword(
    keyword: str,
    source: Optional[str] = None,
    category: Optional[str] = None,
) -> int:
    """按 keyword + 可选 source/category 删除规则；都未指定则删该词全部。"""
    clauses = ["keyword = ? COLLATE NOCASE"]
    params: list = [keyword]
    if source:
        clauses.append("source = ?")
        params.append(source)
    if category:
        clauses.append("category = ?")
        params.append(category)
    sql = "DELETE FROM keywords WHERE " + " AND ".join(clauses)
    with _conn() as conn:
        cur = conn.execute(sql, params)
        return cur.rowcount


def list_keywords(source: Optional[str] = None) -> list[dict]:
    with _conn() as conn:
        if source:
            rows = conn.execute(
                """SELECT keyword, source, category, match_mode, enabled
                   FROM keywords WHERE source IS NULL OR source = ?
                   ORDER BY created_at""",
                (source,),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT keyword, source, category, match_mode, enabled
                   FROM keywords ORDER BY created_at"""
            ).fetchall()
    return [dict(r) for r in rows]


def set_keyword_enabled(keyword: str, enabled: bool, source: Optional[str] = None) -> int:
    with _conn() as conn:
        if source:
            cur = conn.execute(
                "UPDATE keywords SET enabled = ? WHERE keyword = ? COLLATE NOCASE AND source = ?",
                (1 if enabled else 0, keyword, source),
            )
        else:
            cur = conn.execute(
                "UPDATE keywords SET enabled = ? WHERE keyword = ? COLLATE NOCASE",
                (1 if enabled else 0, keyword),
            )
        conn.commit()
        return cur.rowcount


# ── Blacklist（配置库） ──────────────────────────────────

def add_blacklist(
    keyword: str,
    source: Optional[str] = None,
    match_mode: str = "substring",
) -> bool:
    keyword = (keyword or "").strip()
    if not keyword:
        return False
    from monitor import validate_rule
    validate_rule(keyword, match_mode)
    with _conn() as conn:
        existing = conn.execute(
            """SELECT 1 FROM blacklist
               WHERE keyword = ? COLLATE NOCASE
                 AND (source IS ? OR source = ?)""",
            (keyword, source, source),
        ).fetchone()
        if existing:
            return False
        try:
            conn.execute(
                """INSERT INTO blacklist
                   (keyword, source, match_mode, created_at)
                   VALUES (?, ?, ?, ?)""",
                (keyword, source, match_mode, datetime.utcnow().isoformat()),
            )
            conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False


def remove_blacklist(keyword: str, source: Optional[str] = None) -> int:
    """按 keyword + 可选 source 删除黑名单；source 未指定则删该词全部。"""
    clauses = ["keyword = ? COLLATE NOCASE"]
    params: list = [keyword]
    if source:
        clauses.append("source = ?")
        params.append(source)
    sql = "DELETE FROM blacklist WHERE " + " AND ".join(clauses)
    with _conn() as conn:
        cur = conn.execute(sql, params)
        return cur.rowcount


def list_blacklist(source: Optional[str] = None) -> list[dict]:
    with _conn() as conn:
        if source:
            rows = conn.execute(
                """SELECT keyword, source, match_mode, enabled
                   FROM blacklist WHERE source IS NULL OR source = ?
                   ORDER BY created_at""",
                (source,),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT keyword, source, match_mode, enabled
                   FROM blacklist ORDER BY created_at"""
            ).fetchall()
    return [dict(r) for r in rows]


# ── Feed history（帖子库） ────────────────────────────────

def upsert_feed_items(items: list[dict]) -> None:
    if not items:
        return
    now_dt = datetime.utcnow()
    now = now_dt.isoformat()
    stale = (now_dt - timedelta(seconds=config.FEED_LAST_SEEN_REFRESH_SECONDS)).isoformat()
    rows = [
        (it["post_key"], it["source"], it.get("title") or "", it.get("link") or "",
         it.get("summary") or "", it.get("published") or "", now, now, stale)
        for it in items
    ]
    with _posts_conn() as conn:
        conn.executemany(
            """INSERT INTO feed_items
               (post_key, source, title, link, summary, published, first_seen, last_seen)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(post_key) DO UPDATE SET
                 title=excluded.title, link=excluded.link, summary=excluded.summary,
                 published=excluded.published, last_seen=excluded.last_seen
               WHERE feed_items.title IS NOT excluded.title
                  OR feed_items.link IS NOT excluded.link
                  OR feed_items.summary IS NOT excluded.summary
                  OR feed_items.published IS NOT excluded.published
                  OR feed_items.last_seen < ?""",
            rows,
        )
        conn.commit()


def recent_feed_items(limit: int = 30, exclude_key: Optional[str] = None) -> list[dict]:
    sql = "SELECT post_key, source, title, link, summary, published, last_seen FROM feed_items"
    params: list = []
    if exclude_key:
        sql += " WHERE post_key != ?"
        params.append(exclude_key)
    # 用 first_seen 而非 last_seen：后者每轮轮询都会被刷新，排序无意义
    sql += " ORDER BY first_seen DESC LIMIT ?"
    params.append(limit)
    with _posts_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def backfill_feed_items_from_notifications(limit: int = 5000) -> int:
    """把历史推送记录补进 feed_items，给 AI 行情提供更早的标题/价格。"""
    with _posts_conn() as conn:
        rows = conn.execute(
            """SELECT post_key, source, title, link, sent_at FROM notifications
               ORDER BY id DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        added = 0
        for r in rows:
            cur = conn.execute(
                """INSERT OR IGNORE INTO feed_items
                   (post_key, source, title, link, summary, published, first_seen, last_seen)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (r["post_key"], r["source"], r["title"], r["link"], "", "", r["sent_at"], r["sent_at"]),
            )
            added += cur.rowcount
        conn.commit()
    return added


def cleanup_old_feed_items(keep_days: int = 180) -> None:
    """旧接口：直接删除。归档开启时不使用，保留给回滚场景。"""
    cutoff = (datetime.utcnow() - timedelta(days=keep_days)).isoformat()
    with _posts_conn() as conn:
        conn.execute("DELETE FROM feed_items WHERE last_seen < ?", (cutoff,))
        conn.commit()


def archive_and_prune(force: bool = False) -> dict:
    """把超窗条目搬进按月归档，并清理过期归档。

    频率由 ARCHIVE_SCHEDULE 控制：monthly 按自然月判断，其余按 ARCHIVE_INTERVAL_SECONDS 秒数节流。
    返回 {"archived": N, "months": {...}, "purged": ["YYYY-MM", ...]}。
    归档关闭时返回空 dict，调用方应回退到 cleanup_old_feed_items。
    """
    if not config.ARCHIVE_ENABLED:
        return {}

    now = datetime.utcnow()
    if not force:
        last = get_setting("archive:last_run")
        if last:
            try:
                last_run = datetime.fromisoformat(last)
            except ValueError:
                last_run = None
            if last_run is not None:
                if config.ARCHIVE_SCHEDULE == "monthly":
                    # 按自然月：本月已跑过就跳过
                    if (last_run.year, last_run.month) == (now.year, now.month):
                        return {}
                elif (now - last_run).total_seconds() < config.ARCHIVE_INTERVAL_SECONDS:
                    return {}

    result = archive.archive_pending(db_path=config.POSTS_DB_PATH)
    retention = archive.parse_retention(config.ARCHIVE_RETENTION)
    result["purged"] = archive.purge_expired(retention=retention, now=now)
    set_setting("archive:last_run", now.isoformat())
    return result


def query_feed_items(
    since: Optional[str] = None,
    until: Optional[str] = None,
    source: Optional[str] = None,
    tokens: Optional[list[str]] = None,
    limit: int = 100,
) -> list[dict]:
    """按时间范围查热库 + 归档；tokens 会在标题/摘要里做包含匹配。"""
    if not config.ARCHIVE_ENABLED:
        # 归档关闭时只查热库，保持行为可预期
        return archive.query(
            since=since, until=until, source=source, tokens=tokens,
            limit=limit, include_archives=False,
        )
    return archive.query(
        since=since, until=until, source=source, tokens=tokens, limit=limit
    )


def count_feed_items(
    since: Optional[str] = None,
    until: Optional[str] = None,
    source: Optional[str] = None,
) -> int:
    return archive.count(since=since, until=until, source=source)


def feed_archive_stats() -> dict:
    return archive.stats()


# ── Seen posts（帖子库） ─────────────────────────────────

def is_seen(post_key: str) -> bool:
    with _posts_conn() as conn:
        return (
            conn.execute(
                "SELECT 1 FROM seen_posts WHERE post_key = ?", (post_key,)
            ).fetchone()
            is not None
        )


def mark_seen(post_key: str) -> None:
    with _posts_conn() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO seen_posts (post_key, seen_at) VALUES (?, ?)",
            (post_key, datetime.utcnow().isoformat()),
        )
        conn.commit()


def mark_many_seen(post_keys: list[str]) -> None:
    now = datetime.utcnow().isoformat()
    with _posts_conn() as conn:
        conn.executemany(
            "INSERT OR IGNORE INTO seen_posts (post_key, seen_at) VALUES (?, ?)",
            [(k, now) for k in post_keys],
        )
        conn.commit()


def _maintenance_due(key: str, interval: int, now: Optional[datetime] = None) -> bool:
    """维护任务的节流闸：同一 key 在 interval 秒内只放行一次（只判断，不记账）。"""
    if interval <= 0:
        return True
    now = now or datetime.utcnow()
    last = get_setting(f"maintenance:{key}")
    if last:
        try:
            if (now - datetime.fromisoformat(last)).total_seconds() < interval:
                return False
        except ValueError:
            pass
    return True


def _mark_maintenance(key: str) -> None:
    """清理成功后再记账，失败不会被跳过一小时。"""
    set_setting(f"maintenance:{key}", datetime.utcnow().isoformat())


def cleanup_old_seen(keep_days: int = 7, interval: Optional[int] = None) -> None:
    interval = config.MAINTENANCE_INTERVAL_SECONDS if interval is None else interval
    if not _maintenance_due("seen", interval):
        return
    cutoff = (datetime.utcnow() - timedelta(days=keep_days)).isoformat()
    with _posts_conn() as conn:
        conn.execute("DELETE FROM seen_posts WHERE seen_at < ?", (cutoff,))
        conn.commit()
    _mark_maintenance("seen")


# ── Notifications（帖子库） ──────────────────────────────

def log_notification(
    post_key: str,
    post_id: str,
    source: str,
    keyword: str,
    title: str,
    link: str,
    category: str,
    author: str,
    status: str = "sent",
    ai_used: bool = False,
) -> None:
    with _posts_conn() as conn:
        conn.execute(
            """INSERT INTO notifications
               (post_key, post_id, source, keyword, title, link, category,
                author, status, ai_used, sent_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (post_key, post_id, source, keyword, title, link, category,
             author, status, 1 if ai_used else 0, datetime.utcnow().isoformat()),
        )
        conn.commit()


def get_history(limit: int = 10) -> list[dict]:
    with _posts_conn() as conn:
        rows = conn.execute(
            """SELECT post_id, source,
                      GROUP_CONCAT(DISTINCT keyword) AS keywords,
                      title, link, category, author,
                      MIN(status) AS status,
                      MAX(ai_used) AS ai_used,
                      MAX(sent_at) AS sent_at
               FROM notifications
               GROUP BY post_key
               ORDER BY sent_at DESC
               LIMIT ?""",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def notifications_since(since: str) -> list[dict]:
    """排行窗口内全部通知，先按帖子聚合，不预先截断候选集合。"""
    with _posts_conn() as conn:
        rows = conn.execute(
            """SELECT post_key, source, title, link, MAX(sent_at) AS sent_at
               FROM notifications
               WHERE sent_at >= ?
               GROUP BY post_key
               ORDER BY sent_at DESC""",
            (since,),
        ).fetchall()
    return [dict(row) for row in rows]


def cleanup_old_notifications(keep_days: int = 30, interval: Optional[int] = None) -> None:
    interval = config.MAINTENANCE_INTERVAL_SECONDS if interval is None else interval
    if not _maintenance_due("notifications", interval):
        return
    cutoff = (datetime.utcnow() - timedelta(days=keep_days)).isoformat()
    with _posts_conn() as conn:
        conn.execute("DELETE FROM notifications WHERE sent_at < ?", (cutoff,))
        conn.commit()
    _mark_maintenance("notifications")


def count_notifications() -> int:
    with _posts_conn() as conn:
        return int(conn.execute("SELECT COUNT(*) FROM notifications").fetchone()[0])


def mark_notifications_ai(post_key: str) -> None:
    """分开推送时，AI 消息送达后把该帖的通知记录标记为已用 AI。"""
    with _posts_conn() as conn:
        conn.execute(
            "UPDATE notifications SET ai_used = 1 WHERE post_key = ?", (post_key,)
        )
        conn.commit()


def notifications_ai_done(post_key: str) -> bool:
    """该帖通知是否已标记 AI 完成（用于重启后判断队列项是否只差收尾）。"""
    with _posts_conn() as conn:
        row = conn.execute(
            "SELECT ai_used FROM notifications WHERE post_key = ? LIMIT 1", (post_key,)
        ).fetchone()
    return bool(row and row["ai_used"])


# ── Settings（配置库） ───────────────────────────────────

def get_setting(key: str) -> Optional[str]:
    with _conn() as conn:
        row = conn.execute(
            "SELECT value FROM settings WHERE key = ?", (key,)
        ).fetchone()
    return row["value"] if row else None


def set_setting(key: str, value: str) -> None:
    with _conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
            (key, value),
        )
        conn.commit()


_AI_OUTBOX_COLUMNS = {
    "tg_attempts": "INTEGER NOT NULL DEFAULT 0",
    "hook_attempts": "INTEGER NOT NULL DEFAULT 0",
    "tg_next_at": "REAL NOT NULL DEFAULT 0",
    "hook_next_at": "REAL NOT NULL DEFAULT 0",
}


def _ensure_ai_outbox(conn) -> None:
    """建表并补齐旧版本缺少的列，兼容已部署的配置库。"""
    conn.execute(
        """CREATE TABLE IF NOT EXISTS ai_switch_outbox (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            previous TEXT NOT NULL,
            current TEXT NOT NULL,
            reason TEXT NOT NULL,
            tg_done INTEGER NOT NULL DEFAULT 0,
            hook_done INTEGER NOT NULL DEFAULT 0,
            tg_attempts INTEGER NOT NULL DEFAULT 0,
            hook_attempts INTEGER NOT NULL DEFAULT 0,
            tg_next_at REAL NOT NULL DEFAULT 0,
            hook_next_at REAL NOT NULL DEFAULT 0
        )"""
    )
    existing = {row[1] for row in conn.execute("PRAGMA table_info(ai_switch_outbox)")}
    for name, ddl in _AI_OUTBOX_COLUMNS.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE ai_switch_outbox ADD COLUMN {name} {ddl}")


def add_ai_switch_event(previous: str, current: str, reason: str) -> None:
    with _conn() as conn:
        _ensure_ai_outbox(conn)
        conn.execute(
            "INSERT INTO ai_switch_outbox(previous,current,reason) VALUES(?,?,?)",
            (previous, current, reason),
        )


def pending_ai_switch_events(limit: int = 20) -> list[dict]:
    with _conn() as conn:
        _ensure_ai_outbox(conn)
        rows = conn.execute(
            "SELECT * FROM ai_switch_outbox ORDER BY id LIMIT ?", (max(1, limit),)
        ).fetchall()
    return [dict(r) for r in rows]


def due_ai_switch_events(now: float, limit: int = 20) -> list[dict]:
    """只选有渠道到期的事件，避免退避中的前排事件饿死后排。"""
    with _conn() as conn:
        _ensure_ai_outbox(conn)
        rows = conn.execute(
            """SELECT * FROM ai_switch_outbox
               WHERE (tg_done=0 AND tg_next_at<=?) OR (hook_done=0 AND hook_next_at<=?)
               ORDER BY MIN(CASE WHEN tg_done=0 THEN tg_next_at ELSE 1e30 END,
                            CASE WHEN hook_done=0 THEN hook_next_at ELSE 1e30 END), id
               LIMIT ?""", (now, now, max(1, limit))
        ).fetchall()
    return [dict(row) for row in rows]


def pending_ai_switch_event():
    events = pending_ai_switch_events(1)
    return events[0] if events else None


def mark_ai_switch_delivery(event_id: int, channel: str) -> None:
    """channel 为 tg / hook；两个渠道都完成后删除事件。"""
    if channel not in ("tg", "hook"):
        raise ValueError("invalid delivery channel")
    with _conn() as conn:
        _ensure_ai_outbox(conn)
        conn.execute(f"UPDATE ai_switch_outbox SET {channel}_done=1 WHERE id=?", (event_id,))
        conn.execute("DELETE FROM ai_switch_outbox WHERE id=? AND tg_done=1 AND hook_done=1", (event_id,))


def record_ai_switch_failure(event_id: int, channel: str, attempts: int, next_at: float) -> None:
    """记录渠道失败次数与下次重试时间，不阻塞其它事件。"""
    if channel not in ("tg", "hook"):
        raise ValueError("invalid delivery channel")
    with _conn() as conn:
        _ensure_ai_outbox(conn)
        conn.execute(
            f"UPDATE ai_switch_outbox SET {channel}_attempts=?, {channel}_next_at=? WHERE id=?",
            (attempts, next_at, event_id),
        )


# ── 推送队列（跨重启保留待发送状态） ─────────────────────
def _ensure_push_tables(conn) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS delivery_queue (
            post_key   TEXT PRIMARY KEY,
            post       TEXT NOT NULL,
            keywords   TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS push_messages (
            message_key TEXT PRIMARY KEY,
            html_text   TEXT NOT NULL,
            plain_text  TEXT NOT NULL,
            targets     TEXT NOT NULL,
            done        TEXT NOT NULL DEFAULT '[]',
            attempts    INTEGER NOT NULL DEFAULT 0,
            next_at     REAL NOT NULL DEFAULT 0,
            created_at  TEXT NOT NULL
        );
        """
    )


def enqueue_delivery(post_key: str, post: dict, keywords: list[str]) -> None:
    """命中后先落库：进程重启也还能补推。"""
    with _conn() as conn:
        _ensure_push_tables(conn)
        conn.execute(
            "INSERT OR IGNORE INTO delivery_queue (post_key, post, keywords, created_at)"
            " VALUES (?, ?, ?, ?)",
            (post_key, json.dumps(post, ensure_ascii=False),
             json.dumps(list(keywords), ensure_ascii=False), datetime.utcnow().isoformat()),
        )


def pending_deliveries() -> list[dict]:
    """所有还没推送成功的帖子（按入队顺序）。"""
    with _conn() as conn:
        _ensure_push_tables(conn)
        rows = conn.execute(
            "SELECT post_key, post, keywords FROM delivery_queue ORDER BY created_at"
        ).fetchall()
    out = []
    for row in rows:
        try:
            post = json.loads(row["post"] or "{}")
            kws = json.loads(row["keywords"] or "[]")
        except ValueError:
            continue
        if isinstance(post, dict):
            out.append({"post_key": row["post_key"], "post": post,
                        "keywords": [k for k in kws if isinstance(k, str)]})
    return out


def remove_delivery(post_key: str) -> None:
    """全部渠道送达后才删；未送达的留在库里等下一轮。"""
    with _conn() as conn:
        _ensure_push_tables(conn)
        conn.execute("DELETE FROM delivery_queue WHERE post_key = ?", (post_key,))


def _decode_push(row) -> dict:
    try:
        targets = json.loads(row["targets"] or "[]")
        done = json.loads(row["done"] or "[]")
    except ValueError:
        targets, done = [], []
    return {
        "message_key": row["message_key"],
        "html_text": row["html_text"],
        "plain_text": row["plain_text"],
        "targets": [t for t in targets if isinstance(t, str)],
        "done": [t for t in done if isinstance(t, str)],
        "attempts": int(row["attempts"] or 0),
        "next_at": float(row["next_at"] or 0),
    }


def ensure_push_message(message_key: str, html_text: str, plain_text: str,
                        targets: list[str]) -> dict:
    """冻结一条消息的正文与目标集合；已存在时不覆盖，保证重试内容一致。"""
    with _conn() as conn:
        _ensure_push_tables(conn)
        conn.execute(
            "INSERT OR IGNORE INTO push_messages"
            " (message_key, html_text, plain_text, targets, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (message_key, html_text, plain_text,
             json.dumps([t for t in targets if t], ensure_ascii=False),
             datetime.utcnow().isoformat()),
        )
        row = conn.execute(
            "SELECT * FROM push_messages WHERE message_key = ?", (message_key,)
        ).fetchone()
    return _decode_push(row)


def get_push_message(message_key: str) -> Optional[dict]:
    with _conn() as conn:
        _ensure_push_tables(conn)
        row = conn.execute(
            "SELECT * FROM push_messages WHERE message_key = ?", (message_key,)
        ).fetchone()
    return _decode_push(row) if row else None


def pending_push_messages(now: Optional[float] = None) -> list[dict]:
    """还没在全部目标上送达、且已过退避时间的消息。"""
    with _conn() as conn:
        _ensure_push_tables(conn)
        rows = conn.execute("SELECT * FROM push_messages ORDER BY created_at").fetchall()
    out = []
    for row in rows:
        msg = _decode_push(row)
        if all(t in msg["done"] for t in msg["targets"]):
            continue
        if now is not None and msg["next_at"] > now:
            continue
        out.append(msg)
    return out


def mark_push_target(message_key: str, target: str) -> dict:
    """单个渠道/端点送达后立即记账，重启后不会重复发送。"""
    with _conn() as conn:
        _ensure_push_tables(conn)
        row = conn.execute(
            "SELECT * FROM push_messages WHERE message_key = ?", (message_key,)
        ).fetchone()
        if row is None:
            return {}
        msg = _decode_push(row)
        done = msg["done"]
        if target not in done:
            done.append(target)
        conn.execute(
            "UPDATE push_messages SET done = ? WHERE message_key = ?",
            (json.dumps(done, ensure_ascii=False), message_key),
        )
        row = conn.execute(
            "SELECT * FROM push_messages WHERE message_key = ?", (message_key,)
        ).fetchone()
    return _decode_push(row)


def defer_push_message(message_key: str, next_at: float) -> None:
    """本轮没发全：累计尝试次数并设定退避时间。"""
    with _conn() as conn:
        _ensure_push_tables(conn)
        conn.execute(
            "UPDATE push_messages SET attempts = attempts + 1, next_at = ?"
            " WHERE message_key = ?",
            (next_at, message_key),
        )


def delete_push_message(message_key: str) -> None:
    with _conn() as conn:
        _ensure_push_tables(conn)
        conn.execute("DELETE FROM push_messages WHERE message_key = ?", (message_key,))
