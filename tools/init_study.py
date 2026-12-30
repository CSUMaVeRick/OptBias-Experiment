"""One-off initialization of study.sqlite3, separate from normal app startup."""
import argparse
import os
import sqlite3
import sys
from contextlib import closing
from datetime import datetime
from itertools import zip_longest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from storage import DEFAULT_DATA_DIR, Store


def _verify(db, path, tables):
    """Replay the saved SQL and compare every stored field before clearing anything."""
    with closing(sqlite3.connect(":memory:")) as restored:
        restored.executescript(path.read_bytes().decode("utf-8"))
        if (restored.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
                or restored.execute("PRAGMA foreign_key_check").fetchone()):
            raise ValueError("备份还原后未通过完整性检查。")
        for table in tables:
            query = f"SELECT * FROM {table} ORDER BY id"
            if any(a != b for a, b in zip_longest(db.execute(query), restored.execute(query))):
                raise ValueError(f"备份中的 {table} 与原表不一致。")


def _backup(db, directory, tables):
    directory.mkdir(exist_ok=True)
    now = datetime.now()
    path = directory / now.strftime("%Y%m%d_%H%M%S_bak.sql")
    if path.exists() or path.with_suffix(".sql.partial").exists():
        path = directory / now.strftime("%Y%m%d_%H%M%S_%f_bak.sql")
    partial = path.with_suffix(".sql.partial")
    out = partial.open("x", encoding="utf-8", newline="\n")
    try:
        with out:
            # iterdump can emit child rows before the referenced sessions.
            out.write("PRAGMA foreign_keys=OFF;\n")
            for statement in db.iterdump():
                out.write(statement + "\n")
            out.write("PRAGMA foreign_keys=ON;\n")
            out.flush()
            os.fsync(out.fileno())
        _verify(db, partial, tables)
        if path.exists():
            raise FileExistsError(f"备份文件已存在：{path}")
        partial.rename(path)
    except Exception:
        partial.unlink(missing_ok=True)
        raise
    return path


def initialize(directory=DEFAULT_DATA_DIR) -> Path | None:
    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "study.sqlite3"
    if path.is_symlink() or (path.exists() and path.stat().st_nlink > 1):
        raise ValueError("正式库路径指向链接，请检查数据目录。")
    backup = None
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA journal_mode=WAL")
        # Hold the write lock from the first read until both tables are empty.
        db.execute("BEGIN IMMEDIATE")
        tables = {r[0] for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*'"
        )}
        if tables not in (set(), {"sessions"}, {"sessions", "events"}):
            raise ValueError("数据库表结构与实验不符，请检查数据目录。")
        if any(db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() for table in tables):
            backup = _backup(db, directory / "backups", tables)
            if "events" in tables:
                db.execute("DELETE FROM events")
            db.execute("DELETE FROM sessions")
        Store.ensure_schema(db)
        if db.execute("SELECT EXISTS(SELECT 1 FROM sessions) OR EXISTS(SELECT 1 FROM events)").fetchone()[0]:
            raise ValueError("正式库中仍有记录。")
    return backup


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="新一轮招募前使用。备份并清空正式库，保留测试库。")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR, help="与 app.py 使用相同的数据目录")
    args = parser.parse_args()
    try:
        backup = initialize(args.data_dir)
    except (OSError, sqlite3.Error, ValueError) as exc:
        parser.exit(1, f"初始化失败，未清空原数据。{exc}\n")
    print(f"已验证备份 {backup}" if backup else "正式库原本没有记录，未生成备份。")
    print(f"正式库已就绪，0 条会话，0 条事件。{args.data_dir.resolve() / 'study.sqlite3'}")
