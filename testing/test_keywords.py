# -*- coding: utf-8 -*-
"""阶段三：关键词库 CRUD + db 新函数的测试。"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pbnews.db import (
    get_article, init_db, list_articles_v2, mark_read, refresh_all_scores,
    toggle_fav, upsert_articles,
)
from pbnews.fetcher import Article
from pbnews.keywords import (
    DEFAULT_KEYWORDS, add_keyword, keyword_exists, list_keywords,
    remove_keyword, seed_default_keywords, set_keyword_enabled,
)


def _fresh_conn():
    tmp = tempfile.mkdtemp()
    db_path = os.path.join(tmp, "news.db")
    import sqlite3
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    init_db(conn)
    return conn, tmp


def test_seed_default_keywords_runs_once():
    conn, _ = _fresh_conn()
    n = seed_default_keywords(conn)
    assert n > 0
    rows = list_keywords(conn, only_enabled=False)
    assert len(rows) == n
    # 第二次调用不会重复写
    n2 = seed_default_keywords(conn)
    assert n2 == 0
    rows2 = list_keywords(conn, only_enabled=False)
    assert len(rows2) == n


def test_add_and_remove_keyword():
    conn, _ = _fresh_conn()
    seed_default_keywords(conn)
    # 能添加一个新的
    ok = add_keyword(conn, "大熊猫")
    assert ok is True
    assert keyword_exists(conn, "大熊猫")
    # 重复的加不进去
    ok2 = add_keyword(conn, "大熊猫")
    assert ok2 is False
    # 太短的加不进去
    ok3 = add_keyword(conn, "龙")
    assert ok3 is False
    # 删除
    removed = remove_keyword(conn, "大熊猫")
    assert removed is True
    assert not keyword_exists(conn, "大熊猫")


def test_enable_disable_keyword():
    conn, _ = _fresh_conn()
    seed_default_keywords(conn)
    # 禁用一个关键词
    changed = set_keyword_enabled(conn, "恐龙", False)
    assert changed is True
    enabled = list_keywords(conn, only_enabled=True)
    all_ = list_keywords(conn, only_enabled=False)
    assert len(all_) > len(enabled)
    # 再启用
    set_keyword_enabled(conn, "恐龙", True)
    enabled2 = list_keywords(conn, only_enabled=True)
    assert len(enabled2) == len(all_)


def test_mark_read_and_toggle_fav():
    conn, _ = _fresh_conn()
    init_db(conn)
    # 插入一条测试文章
    art = Article(
        uid="test-read-fav",
        source_id="phys",
        source_name="Phys.org",
        url="https://example.com/x",
        title="Dinosaur Fossil Discovery",
        summary="Old dinosaur bones found in China",
        lang="en",
        published_at="2025-06-10 12:00:00",
        fetched_at="2025-06-10 12:30:00",
    )
    upsert_articles(conn, [art])

    # 默认未读、未收藏
    row = get_article(conn, "test-read-fav")
    assert int(row["is_read"]) == 0
    assert int(row["is_fav"]) == 0

    # 标记已读
    mark_read(conn, "test-read-fav", True)
    row = get_article(conn, "test-read-fav")
    assert int(row["is_read"]) == 1

    # 收藏切换
    fav = toggle_fav(conn, "test-read-fav")
    assert fav == 1
    row = get_article(conn, "test-read-fav")
    assert int(row["is_fav"]) == 1
    fav2 = toggle_fav(conn, "test-read-fav")
    assert fav2 == 0


def test_refresh_all_scores_updates_all_rows():
    conn, _ = _fresh_conn()
    init_db(conn)
    articles = [
        Article(
            uid=f"a-{i}", source_id="phys", source_name="P",
            url=f"https://example.com/{i}",
            title=title, summary="", lang="en",
            published_at="2025-06-10 12:00:00",
            fetched_at="2025-06-10 12:30:00",
        )
        for i, title in enumerate([
            "霸王龙化石新发现",  # 关键词命中
            "无关新闻标题",     # 不命中
            "恐龙与猛犸",      # 多命中
        ])
    ]
    upsert_articles(conn, articles)

    n = refresh_all_scores(conn, ["霸王龙", "恐龙", "猛犸"])
    assert n == 3

    # 验证打分结果
    r1 = get_article(conn, "a-0")
    assert int(r1["score"]) >= 3
    assert "霸王龙" in (r1["keywords_hit"] or "")
    r2 = get_article(conn, "a-1")
    assert int(r2["score"]) == 0
    assert not (r2["keywords_hit"] or "")
    r3 = get_article(conn, "a-2")
    assert int(r3["score"]) >= 6  # 恐龙+猛犸都在标题


def test_list_articles_v2_filter_combinations():
    conn, _ = _fresh_conn()
    init_db(conn)
    seed_default_keywords(conn)
    articles = [
        Article(uid="b1", source_id="ivpp", source_name="IVPP",
                url="https://x/1", title="古人类化石大发现", summary="",
                lang="zh", published_at="2025-06-10 12:00:00",
                fetched_at="2025-06-10 12:30:00"),
        Article(uid="b2", source_id="phys", source_name="Phys",
                url="https://x/2", title="A dinosaur fossil",
                summary="New find", lang="en",
                published_at="2025-06-09 12:00:00",
                fetched_at="2025-06-09 12:30:00"),
        Article(uid="b3", source_id="sciencedaily", source_name="SD",
                url="https://x/3", title="无关新闻", summary="完全无关",
                lang="zh", published_at="2025-06-08 12:00:00",
                fetched_at="2025-06-08 12:30:00"),
    ]
    upsert_articles(conn, articles)
    refresh_all_scores(conn, [r["word"] for r in list_keywords(conn, True)])

    # only_hot —— 只有标题命中或 ivpp 等得高分的
    hot = list_articles_v2(conn, only_hot=True, threshold=4)
    assert len(hot) >= 1  # 至少 ivpp 那条（古人类+ivpp+时效）

    # 给 b2 收藏 + 标记 b1 已读
    toggle_fav(conn, "b2")
    mark_read(conn, "b1", True)

    # only_fav
    favs = list_articles_v2(conn, only_fav=True)
    assert [r["uid"] for r in favs] == ["b2"]

    # only_unread
    unread = list_articles_v2(conn, only_unread=True)
    uids = {r["uid"] for r in unread}
    assert "b1" not in uids
    assert "b2" in uids

    # source + keyword 组合
    kw = list_articles_v2(conn, source_id="phys", keyword="dinosaur")
    assert [r["uid"] for r in kw] == ["b2"]
