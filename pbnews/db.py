# -*- coding: utf-8 -*-
"""本地 SQLite 数据库：新闻、关键词、设置。

注意：日志模式固定用 DELETE，不用 WAL。
本机曾出现 -wal/-shm 临时文件被外部清理导致数据异常的情况，DELETE 更稳。
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .paths import db_path

SCHEMA = """
CREATE TABLE IF NOT EXISTS articles (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    uid          TEXT NOT NULL UNIQUE,
    source_id    TEXT NOT NULL,
    source_name  TEXT NOT NULL,
    url          TEXT NOT NULL,
    title        TEXT NOT NULL,
    summary      TEXT NOT NULL DEFAULT '',
    lang         TEXT NOT NULL DEFAULT 'zh',
    published_at TEXT NOT NULL DEFAULT '',
    fetched_at   TEXT NOT NULL DEFAULT '',
    title_zh     TEXT NOT NULL DEFAULT '',
    summary_zh   TEXT NOT NULL DEFAULT '',
    body         TEXT NOT NULL DEFAULT '',
    body_zh      TEXT NOT NULL DEFAULT '',
    is_read      INTEGER NOT NULL DEFAULT 0,
    is_fav       INTEGER NOT NULL DEFAULT 0,
    score        INTEGER NOT NULL DEFAULT 0,
    keywords_hit TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_articles_pub ON articles(published_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_articles_source ON articles(source_id, published_at DESC);

CREATE TABLE IF NOT EXISTS keywords (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    word    TEXT NOT NULL UNIQUE,
    enabled INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS custom_sources (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    url        TEXT NOT NULL,
    lang       TEXT NOT NULL DEFAULT 'zh',
    enabled    INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT ''
);
"""


@dataclass
class Article:
    uid: str
    source_id: str
    source_name: str
    url: str
    title: str
    summary: str = ""
    lang: str = "zh"
    published_at: str = ""
    fetched_at: str = ""
    title_zh: str = ""
    summary_zh: str = ""
    body: str = ""
    body_zh: str = ""
    score: int = 0
    keywords_hit: str = ""


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def connect(path: str | Path | None = None) -> sqlite3.Connection:
    p = Path(path) if path else db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=DELETE")
    conn.execute("PRAGMA synchronous=FULL")
    return conn


def init_db(conn: sqlite3.Connection | None = None) -> sqlite3.Connection:
    own = conn is None
    c = conn or connect()
    c.executescript(SCHEMA)
    c.commit()
    if own:
        return c
    return conn  # type: ignore[return-value]


def upsert_articles(conn: sqlite3.Connection, articles: list[Article]) -> tuple[int, int]:
    """写入新闻，返回 (新增条数, 已存在条数)。

    已存在的条目只刷新来源/标题/摘要/发布时间，不覆盖已读、收藏和译文。
    """
    new_count = 0
    for a in articles:
        exists = conn.execute("SELECT 1 FROM articles WHERE uid = ?", (a.uid,)).fetchone()
        conn.execute(
            """
            INSERT INTO articles
                (uid, source_id, source_name, url, title, summary, lang,
                 published_at, fetched_at, title_zh, summary_zh, body, body_zh,
                 is_read, is_fav, score, keywords_hit)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?)
            ON CONFLICT(uid) DO UPDATE SET
                source_id    = excluded.source_id,
                source_name  = excluded.source_name,
                url          = excluded.url,
                title        = excluded.title,
                summary      = excluded.summary,
                lang         = excluded.lang,
                published_at = excluded.published_at,
                fetched_at   = excluded.fetched_at
            """,
            (
                a.uid, a.source_id, a.source_name, a.url, a.title, a.summary, a.lang,
                a.published_at, a.fetched_at or now_text(), a.title_zh, a.summary_zh,
                a.body, a.body_zh, a.score, a.keywords_hit,
            ),
        )
        if not exists:
            new_count += 1
    conn.commit()
    return new_count, len(articles) - new_count


def list_articles(
    conn: sqlite3.Connection,
    source_id: str | None = None,
    since: str | None = None,
    keyword: str | None = None,
    limit: int = 300,
    only_fav: bool = False,
    only_unread: bool = False,
) -> list[sqlite3.Row]:
    sql = "SELECT * FROM articles WHERE 1 = 1"
    args: list[object] = []
    if source_id:
        sql += " AND source_id = ?"
        args.append(source_id)
    if since:
        sql += " AND published_at >= ?"
        args.append(since)
    if keyword:
        like = f"%{keyword}%"
        sql += (
            " AND (title LIKE ? OR summary LIKE ? OR title_zh LIKE ?"
            " OR summary_zh LIKE ? OR body LIKE ? OR body_zh LIKE ?)"
        )
        args.extend([like] * 6)
    if only_fav:
        sql += " AND is_fav = 1"
    if only_unread:
        sql += " AND is_read = 0"
    sql += " ORDER BY published_at DESC, id DESC LIMIT ?"
    args.append(limit)
    return conn.execute(sql, args).fetchall()


def get_article(conn: sqlite3.Connection, uid: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM articles WHERE uid = ?", (uid,)).fetchone()


def count_articles(conn: sqlite3.Connection, since: str | None = None) -> int:
    if since:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM articles WHERE published_at >= ?", (since,)
        ).fetchone()
    else:
        row = conn.execute("SELECT COUNT(*) AS n FROM articles").fetchone()
    return int(row["n"])


def mark_read(conn: sqlite3.Connection, uid: str, is_read: bool = True) -> None:
    conn.execute("UPDATE articles SET is_read = ? WHERE uid = ?", (1 if is_read else 0, uid))
    conn.commit()


def toggle_fav(conn: sqlite3.Connection, uid: str) -> int:
    """切换收藏状态，返回切换后的值（0/1）。"""
    row = conn.execute("SELECT is_fav FROM articles WHERE uid = ?", (uid,)).fetchone()
    if not row:
        return 0
    new_val = 0 if int(row["is_fav"]) else 1
    conn.execute("UPDATE articles SET is_fav = ? WHERE uid = ?", (new_val, uid))
    conn.commit()
    return new_val


def set_score_and_hits(conn: sqlite3.Connection, uid: str, score: int, hits_text: str) -> None:
    conn.execute(
        "UPDATE articles SET score = ?, keywords_hit = ? WHERE uid = ?",
        (score, hits_text, uid),
    )
    conn.commit()


def refresh_all_scores(conn: sqlite3.Connection, keywords: list[str]) -> int:
    """用当前关键词库给所有文章重新打分，返回更新条数。"""
    from .scoring import hits_to_text, score_article

    rows = conn.execute(
        "SELECT uid, title, summary, body, source_id, published_at FROM articles"
    ).fetchall()
    n = 0
    for r in rows:
        score, hits = score_article(
            r["title"], r["summary"], r["body"] or "",
            r["source_id"], r["published_at"], keywords,
        )
        conn.execute(
            "UPDATE articles SET score = ?, keywords_hit = ? WHERE uid = ?",
            (score, hits_to_text(hits), r["uid"]),
        )
        n += 1
    conn.commit()
    return n


def list_articles_v2(
    conn: sqlite3.Connection,
    source_id: str | None = None,
    since: str | None = None,
    keyword: str | None = None,
    limit: int = 300,
    only_fav: bool = False,
    only_unread: bool = False,
    only_hot: bool = False,
    only_hit: bool = False,
    threshold: int = 4,
) -> list[sqlite3.Row]:
    """比 list_articles 多了 only_hot / only_hit 两个筛选；only_hot 会把重点条目排到最前。"""
    sql = "SELECT * FROM articles WHERE 1 = 1"
    args: list[object] = []
    if source_id:
        sql += " AND source_id = ?"
        args.append(source_id)
    if since:
        sql += " AND published_at >= ?"
        args.append(since)
    if keyword:
        like = f"%{keyword}%"
        sql += (
            " AND (title LIKE ? OR summary LIKE ? OR title_zh LIKE ?"
            " OR summary_zh LIKE ? OR body LIKE ? OR body_zh LIKE ?)"
        )
        args.extend([like] * 6)
    if only_fav:
        sql += " AND is_fav = 1"
    if only_unread:
        sql += " AND is_read = 0"
    if only_hot:
        sql += " AND score >= ?"
        args.append(threshold)
    if only_hit:
        sql += " AND keywords_hit <> ''"
    # 重点条目优先，其次按时间倒序
    sql += f" ORDER BY (score >= ?) DESC, score DESC, published_at DESC, id DESC LIMIT ?"
    args.extend([threshold, limit])
    return conn.execute(sql, args).fetchall()


def get_setting(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO settings(key, value) VALUES(?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
    conn.commit()


def today_overview(conn: sqlite3.Connection, since: str, threshold: int = 4) -> dict[str, int]:
    """今日概览：总条数、重点条数、未读条数。"""
    row = conn.execute(
        "SELECT COUNT(*) AS total,"
        " COALESCE(SUM(CASE WHEN score >= ? THEN 1 ELSE 0 END), 0) AS hot,"
        " COALESCE(SUM(CASE WHEN is_read = 0 THEN 1 ELSE 0 END), 0) AS unread"
        " FROM articles WHERE published_at >= ?",
        (threshold, since),
    ).fetchone()
    return {
        "total": int(row["total"] or 0),
        "hot": int(row["hot"] or 0),
        "unread": int(row["unread"] or 0),
    }


# ---------- 自定义新闻源 ----------

def list_custom_sources(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM custom_sources ORDER BY created_at ASC, id ASC"
    ).fetchall()


def add_custom_source(
    conn: sqlite3.Connection, name: str, url: str, lang: str = "zh"
) -> tuple[bool, str]:
    """新增自定义源，返回 (是否成功, 提示语)。"""
    import hashlib

    name = name.strip()
    url = url.strip()
    if not name:
        return False, "请填写网站名称"
    if not url.lower().startswith(("http://", "https://")):
        return False, "网址需要以 http:// 或 https:// 开头"
    if lang not in ("zh", "en"):
        return False, "语言只支持中文或英文"
    exists = conn.execute(
        "SELECT 1 FROM custom_sources WHERE url = ?", (url,)
    ).fetchone()
    if exists:
        return False, "这个网址已经添加过了"
    sid = "custom-" + hashlib.sha1(url.encode("utf-8")).hexdigest()[:8]
    if conn.execute("SELECT 1 FROM custom_sources WHERE id = ?", (sid,)).fetchone():
        return False, "这个网址已经添加过了"
    conn.execute(
        "INSERT INTO custom_sources(id, name, url, lang, enabled, created_at)"
        " VALUES(?, ?, ?, ?, 1, ?)",
        (sid, name, url, lang, now_text()),
    )
    conn.commit()
    return True, "添加成功"


def remove_custom_source(conn: sqlite3.Connection, sid: str) -> bool:
    """删除自定义源，并清掉它已经收进来的新闻。"""
    row = conn.execute("SELECT 1 FROM custom_sources WHERE id = ?", (sid,)).fetchone()
    if not row:
        return False
    conn.execute("DELETE FROM custom_sources WHERE id = ?", (sid,))
    conn.execute("DELETE FROM articles WHERE source_id = ?", (sid,))
    conn.commit()
    return True


def set_custom_source_enabled(conn: sqlite3.Connection, sid: str, enabled: bool) -> bool:
    row = conn.execute("SELECT 1 FROM custom_sources WHERE id = ?", (sid,)).fetchone()
    if not row:
        return False
    conn.execute(
        "UPDATE custom_sources SET enabled = ? WHERE id = ?",
        (1 if enabled else 0, sid),
    )
    conn.commit()
    return True
