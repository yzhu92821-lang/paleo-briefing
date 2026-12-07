# -*- coding: utf-8 -*-
"""重点分打分：根据关键词命中、来源权重、时效性三条规则算一个整数分。

- 关键词命中：每个关键词 +3（标题里）或 +1（摘要/正文里）
- 来源：中科院古脊椎所 +2（一手新闻）
- 时效性：24 小时内 +1
- 总分 ≥ 4 视为重点，界面排最前并标 ★
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Iterable

# 来源权重（source_id -> 加分）
SOURCE_BONUS: dict[str, int] = {
    "ivpp": 2,  # 中科院一手发布
}

DEFAULT_THRESHOLD = 4  # 总分 ≥ 此值视为重点


def parse_dt(text: str) -> datetime | None:
    if not text:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        try:
            return datetime.strptime(text[:10], "%Y-%m-%d")
        except ValueError:
            return None


def score_article(
    title: str,
    summary: str,
    body: str,
    source_id: str,
    published_at: str,
    keywords: Iterable[str],
) -> tuple[int, list[str]]:
    """返回 (总分, 命中的关键词列表)。"""
    hits: list[str] = []
    title_low = (title or "").lower()
    summary_low = (summary or "").lower()
    body_low = (body or "").lower()

    # 关键词
    for kw in keywords:
        kw_low = kw.strip().lower()
        if not kw_low:
            continue
        if kw_low in title_low:
            hits.append(kw)
        elif kw_low in summary_low:
            hits.append(kw)
        elif kw_low in body_low:
            hits.append(kw)
    # 去重保持顺序
    seen: set[str] = set()
    ordered: list[str] = []
    for h in hits:
        if h not in seen:
            seen.add(h)
            ordered.append(h)

    score = 0
    for h in ordered:
        if h.lower() in title_low:
            score += 3
        else:
            score += 1

    # 来源
    score += SOURCE_BONUS.get(source_id, 0)

    # 时效性
    dt = parse_dt(published_at)
    if dt:
        age = datetime.now() - dt
        if age <= timedelta(hours=24):
            score += 1

    return score, ordered


def hits_to_text(hits: Iterable[str]) -> str:
    """把命中列表存成逗号分隔的字符串，存进 DB。"""
    return ",".join(h for h in hits if h).strip(",")
