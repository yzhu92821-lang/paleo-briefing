# -*- coding: utf-8 -*-
"""阶段三：重点分 scoring 的单元测试。"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pbnews.scoring import DEFAULT_THRESHOLD, hits_to_text, parse_dt, score_article


def test_parse_dt_accepts_full_and_date_only():
    assert parse_dt("2025-06-10 14:30:00") is not None
    assert parse_dt("2025-06-10") is not None
    assert parse_dt("") is None
    assert parse_dt("garbage") is None


def test_score_title_hit_gives_three_points():
    score, hits = score_article(
        title="新发现的霸王龙化石改写恐龙演化史",
        summary="", body="", source_id="phys",
        published_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        keywords=["霸王龙"],
    )
    assert "霸王龙" in hits
    # 标题命中 3 分 + 24h 内时效 1 分 = 4
    assert score == 4


def test_score_summary_hit_gives_one_point():
    score, hits = score_article(
        title="一篇普通文章",
        summary="研究发现三叶虫在寒武纪大灭绝中幸存",
        body="", source_id="phys",
        published_at=(datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S"),
        keywords=["三叶虫"],
    )
    assert score == 1  # 摘要命中 1 分，来源和时效性都不触发


def test_score_source_bonus_ivpp():
    score, hits = score_article(
        title="普通新闻标题", summary="普通内容", body="",
        source_id="ivpp",
        published_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        keywords=["根本不存在的关键词"],
    )
    # 只有 ivpp 来源 +2，时效 +1，共 3
    assert score == 3
    assert hits == []


def test_score_no_keywords_zero():
    score, hits = score_article(
        title="完全不相关的新闻", summary="", body="",
        source_id="phys",
        published_at=(datetime.now() - timedelta(days=5)).strftime("%Y-%m-%d %H:%M:%S"),
        keywords=["恐龙", "化石"],
    )
    assert score == 0
    assert hits == []


def test_score_combines_multiple_rules():
    """标题命中 + IVPP + 24h 内 = 重点新闻"""
    score, hits = score_article(
        title="中国古人类化石新发现", summary="", body="",
        source_id="ivpp",
        published_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        keywords=["古人类"],
    )
    # 3(标题) + 2(ivpp) + 1(时效) = 6 ≥ 4 是重点
    assert score == 6
    assert "古人类" in hits
    assert score >= DEFAULT_THRESHOLD


def test_score_hits_dedup_keep_order():
    score, hits = score_article(
        title="恐龙化石与霸王龙", summary="霸王龙再次出现", body="",
        source_id="phys",
        published_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        keywords=["霸王龙", "恐龙"],
    )
    # 两个关键词都在标题里，按关键词出现顺序排列（不是按命中位置）
    assert len(hits) == 2
    assert score == 3 + 3 + 1  # 两个都在标题里：3+3 + 时效 1
    assert "霸王龙" in hits
    assert "恐龙" in hits


def test_hits_to_text():
    assert hits_to_text(["恐龙", "霸王龙"]) == "恐龙,霸王龙"
    assert hits_to_text([]) == ""
    assert hits_to_text(["A"]) == "A"
