# -*- coding: utf-8 -*-
"""关键词库的增删改查。

keywords 表：id / word / enabled
- 自动去重、自动 trim、自动转小写做比较
- 默认带一批常用关键词，首次初始化时写入；之后用户自己改
"""

from __future__ import annotations

import sqlite3


DEFAULT_KEYWORDS: tuple[str, ...] = (
    # 古人类
    "古人类", "丹尼索瓦", "尼安德特", "直立人", "智人", "人类起源", "人类演化",
    "原始人", "北京人", "山顶洞人", "河姆渡", "元谋人", "蓝田人",
    # 恐龙与爬行动物
    "恐龙", "霸王龙", "迅猛龙", "三角龙", "剑龙", "甲龙", "翼龙",
    "始祖鸟", "爬行动物", "白垩纪", "侏罗纪", "三叠纪", "二叠纪",
    # 其他古生物
    "化石", "古生物", "琥珀", "三叶虫", "猛犸", "剑齿虎", "始祖马",
    "澄江", "寒武纪", "大灭绝", "古鱼类", "古鲸", "古灵长类",
    # 热门话题
    "古DNA", "古基因组", "演化", "起源", "演化树",
)


def list_keywords(conn: sqlite3.Connection, only_enabled: bool = True) -> list[sqlite3.Row]:
    if only_enabled:
        return conn.execute("SELECT * FROM keywords WHERE enabled = 1 ORDER BY word").fetchall()
    return conn.execute("SELECT * FROM keywords ORDER BY enabled DESC, word").fetchall()


def keyword_exists(conn: sqlite3.Connection, word: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM keywords WHERE LOWER(word) = ?", (word.strip().lower(),)
    ).fetchone()
    return row is not None


def add_keyword(conn: sqlite3.Connection, word: str) -> bool:
    w = word.strip()
    if len(w) < 2 or keyword_exists(conn, w):
        return False
    conn.execute(
        "INSERT INTO keywords(word, enabled) VALUES(?, 1)", (w,)
    )
    conn.commit()
    return True


def remove_keyword(conn: sqlite3.Connection, word: str) -> bool:
    cur = conn.execute("DELETE FROM keywords WHERE LOWER(word) = ?", (word.strip().lower(),))
    conn.commit()
    return cur.rowcount > 0


def set_keyword_enabled(conn: sqlite3.Connection, word: str, enabled: bool) -> bool:
    cur = conn.execute(
        "UPDATE keywords SET enabled = ? WHERE LOWER(word) = ?",
        (1 if enabled else 0, word.strip().lower()),
    )
    conn.commit()
    return cur.rowcount > 0


def seed_default_keywords(conn: sqlite3.Connection) -> int:
    """首次初始化时写入默认关键词，只写 keywords 表为空时。"""
    existing = conn.execute("SELECT COUNT(*) AS n FROM keywords").fetchone()["n"]
    if existing:
        return 0
    conn.executemany(
        "INSERT OR IGNORE INTO keywords(word, enabled) VALUES(?, 1)",
        [(w,) for w in DEFAULT_KEYWORDS],
    )
    conn.commit()
    return len(DEFAULT_KEYWORDS)
