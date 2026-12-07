# -*- coding: utf-8 -*-
"""数据库测试：去重、保留已读/收藏、筛选。"""

from __future__ import annotations

from pbnews.db import (
    Article,
    connect,
    count_articles,
    get_article,
    get_setting,
    init_db,
    list_articles,
    set_setting,
    upsert_articles,
)


def make(uid: str, source_id: str, title: str, published: str, summary: str = "") -> Article:
    return Article(
        uid=uid,
        source_id=source_id,
        source_name=source_id.upper(),
        url=f"https://example.com/{uid}",
        title=title,
        summary=summary,
        lang="zh" if source_id == "ivpp" else "en",
        published_at=published,
        fetched_at="2026-11-23 09:00:00",
    )


def test_upsert_dedup_and_keep_user_state(tmp_path):
    conn = init_db(connect(tmp_path / "t.db"))
    a = make("u1", "ivpp", "临夏盆地新化石", "2026-11-18 00:00:00")
    b = make("u2", "phys", "Old croc eggshells", "2026-11-22 10:00:00")

    assert upsert_articles(conn, [a, b]) == (2, 0)
    assert count_articles(conn) == 2

    # 模拟用户读过、收藏、产生译文
    conn.execute(
        "UPDATE articles SET is_read = 1, is_fav = 1, title_zh = '译文标题' WHERE uid = 'u1'"
    )
    conn.commit()

    # 再次抓取到同一条（标题有更新）不应覆盖用户状态
    a2 = make("u1", "ivpp", "临夏盆地新化石（更新）", "2026-11-18 00:00:00")
    c = make("u3", "sciencedaily", "New dinosaur", "2026-11-23 08:00:00")
    assert upsert_articles(conn, [a2, c]) == (1, 1)

    row = get_article(conn, "u1")
    assert row["title"] == "临夏盆地新化石（更新）"
    assert row["is_read"] == 1
    assert row["is_fav"] == 1
    assert row["title_zh"] == "译文标题"
    assert count_articles(conn) == 3


def test_list_filters(tmp_path):
    conn = init_db(connect(tmp_path / "t.db"))
    upsert_articles(
        conn,
        [
            make("u1", "ivpp", "恐龙新属种", "2026-11-18 00:00:00"),
            make("u2", "phys", "Fossil bird", "2026-11-22 10:00:00", "ancient bird"),
            make("u3", "sciencedaily", "Dinosaur eggs", "2026-11-23 08:00:00", "eggs found"),
        ],
    )

    assert [r["uid"] for r in list_articles(conn, source_id="ivpp")] == ["u1"]
    assert [r["uid"] for r in list_articles(conn, since="2026-11-22 00:00:00")] == ["u3", "u2"]
    assert {r["uid"] for r in list_articles(conn, keyword="dinosaur")} == {"u3"}
    assert {r["uid"] for r in list_articles(conn, keyword="恐龙")} == {"u1"}
    # 默认按发布时间倒序
    assert [r["uid"] for r in list_articles(conn)] == ["u3", "u2", "u1"]


def test_settings_roundtrip(tmp_path):
    conn = init_db(connect(tmp_path / "t.db"))
    assert get_setting(conn, "font_size", "14") == "14"
    set_setting(conn, "font_size", "16")
    set_setting(conn, "font_size", "18")
    assert get_setting(conn, "font_size", "14") == "18"
