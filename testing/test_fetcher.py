# -*- coding: utf-8 -*-
"""抓取解析测试：不发真实网络请求，全部用固定样本。"""

from __future__ import annotations

from pbnews.fetcher import (
    FetchError,
    canonical_url,
    make_uid,
    parse_ivpp,
    parse_rss,
    phys_relevant,
)
from pbnews.sources import BUILTIN, source_by_id

RSS_SAMPLE = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <title>Test Feed</title>
  <item>
    <title>Dinosaur discovery &amp; more</title>
    <link>https://example.com/a?utm_source=x&amp;id=7#top</link>
    <description><![CDATA[<p>Hello <b>world</b> of fossils.</p>]]></description>
    <pubDate>Sat, 21 Nov 2026 09:25:39 EST</pubDate>
  </item>
  <item>
    <title>Second story</title>
    <link>https://example.com/b</link>
    <description>plain summary</description>
    <pubDate>not a real date</pubDate>
  </item>
  <item>
    <title>Duplicate link</title>
    <link>https://example.com/a?id=7</link>
    <description>same url as first</description>
    <pubDate>Sat, 21 Nov 2026 10:00:00 EST</pubDate>
  </item>
</channel></rss>
"""

IVPP_SAMPLE = """<html><body><ul>
  <li><a href="./202611/t20261118_8311399.html">临夏盆地新化石揭示中国古麟的形态变异与演化趋势</a></li>
  <li><a href="./202611/t20261117_8310172.html">密林深处新发现直立人化石为破解中国人类演化关键谜题再添力证</a></li>
  <li><a href="./202611/t20261117_8310172.html">重复的同一条新闻</a></li>
  <li><a href="./index_1.html">下一页</a></li>
</ul></body></html>
""".encode("utf-8")


def test_source_definitions():
    ids = [s.id for s in BUILTIN]
    assert ids == ["ivpp", "sciencedaily", "phys"]
    assert source_by_id("ivpp").lang == "zh"
    assert source_by_id("nope") is None


def test_canonical_url_strips_tracking_and_fragment():
    got = canonical_url("https://example.com/a?utm_source=x&id=7#top")
    assert got == "https://example.com/a?id=7"


def test_make_uid_is_stable_and_ignores_tracking():
    a = make_uid("https://example.com/a?utm_source=x&id=7#top")
    b = make_uid("https://example.com/a?id=7")
    assert a == b


def test_parse_rss_fields_and_dedup():
    src = source_by_id("sciencedaily")
    items = parse_rss(RSS_SAMPLE, src)
    # 第三条和第一条 URL 相同，应被去重
    assert len(items) == 2
    first = items[0]
    assert first.title == "Dinosaur discovery & more"
    assert first.summary == "Hello world of fossils."
    assert first.lang == "en"
    assert first.source_name == src.name
    assert first.published_at == "2026-11-21 22:25:39"  # EST -> 北京时间
    second = items[1]
    assert second.published_at == ""  # 无法解析的时间留空，不编造


def test_parse_rss_empty_feed_raises():
    empty = b"<?xml version='1.0'?><rss><channel></channel></rss>"
    try:
        parse_rss(empty, source_by_id("phys"))
    except FetchError as exc:
        assert "没有找到新闻条目" in str(exc)
    else:
        raise AssertionError("空订阅源应当报错")


def test_parse_ivpp_links_dates_and_dedup():
    src = source_by_id("ivpp")
    items = parse_ivpp(IVPP_SAMPLE, src, "http://www.ivpp.cas.cn/xwdt/kyjz/")
    assert len(items) == 2
    assert items[0].url == "http://www.ivpp.cas.cn/xwdt/kyjz/202611/t20261118_8311399.html"
    assert items[0].published_at == "2026-11-18 00:00:00"
    assert items[0].lang == "zh"
    assert "临夏盆地" in items[0].title


def test_parse_ivpp_without_articles_raises():
    try:
        parse_ivpp(b"<html><body>nothing</body></html>", source_by_id("ivpp"),
                   "http://www.ivpp.cas.cn/xwdt/kyjz/")
    except FetchError as exc:
        assert "没有找到文章链接" in str(exc)
    else:
        raise AssertionError("没有链接时应当报错")


def _art(title: str, summary: str = ""):
    from pbnews.db import Article

    return Article(uid="x", source_id="phys", source_name="Phys.org",
                   url="https://example.com/x", title=title, summary=summary, lang="en")


def test_phys_relevant_filters_fossil_fuels_and_keeps_paleontology():
    assert phys_relevant(_art("New dinosaur discovered in Argentina"))
    assert phys_relevant(_art("Fossil reef study", "coral fossils"))
    assert not phys_relevant(_art("COP31 climate deal", "fossil fuel emissions must fall"))
    assert not phys_relevant(_art("Stock market rallies"))

