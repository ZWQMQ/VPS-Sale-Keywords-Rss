"""Local poll heartbeat and operational counters. Never persist URLs or payloads."""
import json
import logging
import os
import sqlite3
import tempfile
import time
from contextlib import closing
from pathlib import Path

import config

PULSE = Path(tempfile.gettempdir()) / 'rsshub-poll.json'
state = {}
previous = set()
failures = {}


def start():
    PULSE.unlink(missing_ok=True)


def record(key, *, error=None, count=0):
    item = state.setdefault(key, {})
    if error is None:
        item.update(success=time.time(), entries=count, consecutive=0)
    else:
        item.update(failure=time.time(), reason=type(error).__name__,
                    consecutive=item.get('consecutive', 0) + 1)


def describe(key):
    item = state.get(key, {})
    def age(field):
        return f'{int(time.time()-item[field])} 秒前' if field in item else '无记录'
    return (f"成功 {age('success')}，{item.get('entries', 0)} 条，失败 {age('failure')} "
            f"{item.get('reason', '')}，连续失败 {item.get('consecutive', 0)} 次")


def heartbeat():
    tmp = PULSE.with_suffix('.tmp')
    tmp.write_text(json.dumps({'time': time.time(), 'sources': state, 'failures': failures}))
    tmp.replace(PULSE)


def healthy():
    pulse = json.loads(PULSE.read_text())
    if time.time() - pulse['time'] > max(90, 3 * config.POLL_INTERVAL):
        return False
    for db, table in [(config.DATABASE_PATH, 'settings'), (config.POSTS_DB_PATH, 'feed_items')]:
        uri = Path(db).resolve().as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True, timeout=1)) as conn:
            conn.execute(f'SELECT 1 FROM {table} LIMIT 1')
    return True


def resource_issues():
    issues = set()
    fs = os.statvfs(Path(config.POSTS_DB_PATH).parent)
    if fs.f_bavail < fs.f_blocks * .15:
        issues.add('磁盘可用低于15%')
    if fs.f_files and fs.f_favail < fs.f_files * .1:
        issues.add('inode 可用低于10%')
    mem = {line.split(':')[0]: int(line.split()[1]) for line in Path('/proc/meminfo').read_text().splitlines()}
    if mem['MemAvailable'] < mem['MemTotal'] * .1:
        issues.add('主机可用内存低于10%')
    if mem['SwapFree'] < mem['SwapTotal'] * .2:
        issues.add('Swap 使用超过80%')
    for target, n in failures.items():
        if n >= 3:
            issues.add(f'{target} 连续投递失败')
    backup = Path(os.getenv('BACKUP_DIR', 'data/backups'))
    if backup.is_dir() and not any(time.time()-p.stat().st_mtime < 36*3600 and
            (backup / p.name.replace('posts-', 'rsshub-', 1)).exists() for p in backup.glob('posts-*.db')):
        issues.add('超36小时无成对备份')
    return issues


async def check_resources(context):
    import bot
    global previous
    if not Path('/proc/meminfo').exists():
        return
    issues = resource_issues()
    if issues == previous:
        return
    text = 'RSSHUB ' + ('、'.join(sorted(issues)) or '资源与投递告警已恢复')
    logging.warning('%s', text)
    sent = False
    if bot._telegram_enabled():
        sent = await bot._send_with_retry(context.bot, config.ALLOWED_USER_ID, text)
    if await bot._forward_to_webhooks(text) or sent:
        previous = issues


if __name__ == '__main__':
    raise SystemExit(0 if healthy() else 1)
