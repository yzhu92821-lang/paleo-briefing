# -*- coding: utf-8 -*-
"""内置新闻源定义。

三个源都是公开新闻页，只读取标题/摘要/链接/发布时间。
以后要加源，在 BUILTIN 里追加一条即可（kind 目前支持 rss 和 ivpp）。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    kind: str  # rss / ivpp
    url: str
    lang: str  # zh / en
    home: str = ""  # 网站首页，用于界面展示


BUILTIN: tuple[Source, ...] = (
    Source(
        id="ivpp",
        name="中科院古脊椎所",
        kind="ivpp",
        url="http://www.ivpp.cas.cn/xwdt/kyjz/",
        lang="zh",
        home="http://www.ivpp.cas.cn/",
    ),
    Source(
        id="sciencedaily",
        name="ScienceDaily",
        kind="rss",
        url="https://www.sciencedaily.com/rss/fossils_ruins.xml",
        lang="en",
        home="https://www.sciencedaily.com/news/fossils_ruins/paleontology/",
    ),
    Source(
        id="phys",
        name="Phys.org",
        kind="rss",
        url="https://phys.org/rss-feed/tags/paleontology/",
        lang="en",
        home="https://phys.org/tags/paleontology/",
    ),
)


def source_by_id(sid: str) -> Source | None:
    for s in BUILTIN:
        if s.id == sid:
            return s
    return None


def custom_to_source(row) -> Source:
    """把数据库里的自定义源转成统一的 Source。"""
    return Source(
        id=row["id"],
        name=row["name"],
        kind="rss",
        url=row["url"],
        lang=row["lang"] or "zh",
        home="",
    )


def all_sources(conn, include_disabled: bool = False) -> list[Source]:
    """内置三源 + 已启用的自定义源。"""
    from .db import list_custom_sources

    result = list(BUILTIN)
    for row in list_custom_sources(conn):
        if include_disabled or int(row["enabled"]):
            result.append(custom_to_source(row))
    return result


def source_name_map(conn) -> dict[str, str]:
    """id -> 显示名，含自定义源。"""
    mapping = {s.id: s.name for s in BUILTIN}
    from .db import list_custom_sources

    for row in list_custom_sources(conn):
        mapping[row["id"]] = row["name"]
    return mapping
