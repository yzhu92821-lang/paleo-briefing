# -*- coding: utf-8 -*-
"""阶段五补充：自定义新闻源、设置、今日概览的测试。"""

from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pbnews.db import (
    add_custom_source, get_setting, init_db, list_custom_sources,
    remove_custom_source, set_custom_source_enabled, set_setting,
    today_overview, upsert_articles,
)
from pbnews.fetcher import Article
from pbnews.sources import all_sources


def _fresh_conn():
    tmp = tempfile.mkdtemp()
    conn = sqlite3.connect(os.path.join(tmp, "news.db"))
    conn.row_factory = sqlite3.Row
    init_db(conn)
    return conn


def test_add_custom_source_validates_input():
    conn = _fresh_conn()
    ok, msg = add_custom_source(conn, "", "https://a.com/feed", "zh")
    assert not ok and "名称" in msg
    ok, msg = add_custom_source(conn, "站", "ftp://a.com/feed", "zh")
    assert not ok and "http" in msg
    ok, msg = add_custom_source(conn, "站", "https://a.com/feed", "jp")
    assert not ok and "语言" in msg
    ok, msg = add_custom_source(conn, "站", "https://a.com/feed", "zh")
    assert ok and msg == "添加成功"


def test_add_custom_source_rejects_duplicate():
    conn = _fresh_conn()
    add_custom_source(conn, "站A", "https://a.com/feed", "zh")
    ok, msg = add_custom_source(conn, "站B", "https://a.com/feed", "zh")
    assert not ok and "已经添加过" in msg
    assert len(list_custom_sources(conn)) == 1


def test_all_sources_includes_enabled_custom_only():
    conn = _fresh_conn()
    base = len(all_sources(conn))
    add_custom_source(conn, "新站", "https://b.com/feed", "en")
    assert len(all_sources(conn)) == base + 1
    sid = list_custom_sources(conn)[0]["id"]
    set_custom_source_enabled(conn, sid, False)
    assert len(all_sources(conn)) == base
    assert len(all_sources(conn, include_disabled=True)) == base + 1


def test_remove_custom_source_deletes_its_articles():
    conn = _fresh_conn()
    add_custom_source(conn, "新站", "https://c.com/feed", "en")
    sid = list_custom_sources(conn)[0]["id"]
    upsert_articles(conn, [
        Article(uid="x1", source_id=sid, source_name="新站",
                url="https://c.com/1", title="t", lang="en",
                published_at="2026-01-01 00:00:00", fetched_at="2026-01-01 00:00:00"),
        Article(uid="x2", source_id="phys", source_name="P",
                url="https://p/1", title="t2", lang="en",
                published_at="2026-01-01 00:00:00", fetched_at="2026-01-01 00:00:00"),
    ])
    assert remove_custom_source(conn, sid) is True
    left = conn.execute("SELECT COUNT(*) AS n FROM articles").fetchone()["n"]
    assert left == 1
    assert remove_custom_source(conn, sid) is False


def test_settings_roundtrip_with_defaults():
    conn = _fresh_conn()
    assert get_setting(conn, "auto_translate", "1") == "1"
    set_setting(conn, "auto_translate", "0")
    assert get_setting(conn, "auto_translate", "1") == "0"
    set_setting(conn, "auto_translate", "1")
    assert get_setting(conn, "auto_translate", "0") == "1"


def test_today_overview_counts():
    conn = _fresh_conn()
    upsert_articles(conn, [
        Article(uid="t1", source_id="phys", source_name="P", url="https://1",
                title="a", lang="en", published_at="2026-01-02 08:00:00",
                fetched_at="2026-01-02 08:00:00"),
        Article(uid="t2", source_id="phys", source_name="P", url="https://2",
                title="b", lang="en", published_at="2026-01-02 09:00:00",
                fetched_at="2026-01-02 09:00:00"),
        Article(uid="old", source_id="phys", source_name="P", url="https://3",
                title="c", lang="en", published_at="2026-01-01 08:00:00",
                fetched_at="2026-01-01 08:00:00"),
    ])
    conn.execute("UPDATE articles SET score = 5 WHERE uid = 't1'")
    conn.execute("UPDATE articles SET is_read = 1 WHERE uid = 't2'")
    conn.commit()
    stats = today_overview(conn, "2026-01-02 00:00:00", threshold=4)
    assert stats == {"total": 2, "hot": 1, "unread": 1}
