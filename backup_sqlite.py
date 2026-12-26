"""在线备份 RSSHUB 的 SQLite 数据库。"""
from __future__ import annotations
import os, sqlite3, sys
from datetime import datetime, timedelta
from pathlib import Path
import config

def backup_one(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True); tmp=target.with_suffix(target.suffix+'.tmp'); tmp.unlink(missing_ok=True)
    src=sqlite3.connect(str(source),timeout=30); dst=sqlite3.connect(str(tmp),timeout=30)
    try:
        with dst: src.backup(dst)
    finally: src.close(); dst.close()
    os.replace(tmp,target)

def main()->int:
    backup_dir=Path(os.getenv('BACKUP_DIR','data/backups')); retention_days=max(1,int(os.getenv('BACKUP_RETENTION_DAYS','7'))); stamp=datetime.utcnow().strftime('%Y%m%dT%H%M%SZ')
    for name,source in {'rsshub':Path(config.DATABASE_PATH),'posts':Path(config.POSTS_DB_PATH)}.items():
        if not source.exists(): print(f'skip missing database: {source}',file=sys.stderr); continue
        target=backup_dir/f'{name}-{stamp}.db'; backup_one(source,target)
        with sqlite3.connect(str(target)) as conn: result=conn.execute('PRAGMA quick_check').fetchone()[0]
        if result!='ok': target.unlink(missing_ok=True); raise RuntimeError(f'backup quick_check failed: {target}: {result}')
        print(f'backup ok: {target} ({target.stat().st_size} bytes)')
    cutoff=datetime.utcnow()-timedelta(days=retention_days)
    for path in backup_dir.glob('*.db'):
        if datetime.utcfromtimestamp(path.stat().st_mtime)<cutoff: path.unlink(); print(f'removed old backup: {path}')
    return 0
if __name__=='__main__': raise SystemExit(main())