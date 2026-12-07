# -*- coding: utf-8 -*-
"""抓取三个新闻源，统一转成 Article 列表。

设计要点：
- 每个站两次请求之间至少隔 1.2~1.5 秒，不狂刷别人的网站
- 失败重试 2 次，最终失败抛出中文提示的 FetchError
- 只读公开页面，不需要登录
"""

from __future__ import annotations

import hashlib
import html as html_lib
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import requests
from lxml import html as lxml_html

from .db import Article, now_text
from .sources import Source

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 PaleoBrief/1.0"
)

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6"})

TRACKING_PREFIXES = ("utm_", "spm", "from", "share_token", "isappinstalled")


class FetchError(Exception):
    """抓取失败，message 已经是给人看的中文。"""


def _clean_text(raw: str | None, limit: int | None = None) -> str:
    if not raw:
        return ""
    # 去掉内嵌 HTML 标签，保留可读文字
    text = re.sub(r"<script[\s\S]*?</script>", " ", raw, flags=re.I)
    text = re.sub(r"<style[\s\S]*?</style>", " ", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html_lib.unescape(text)
    text = re.sub(r"[\s\u3000]+", " ", text).strip()
    if limit and len(text) > limit:
        text = text[:limit].rstrip() + "…"
    return text


def canonical_url(url: str) -> str:
    """去掉分享参数和锚点，便于判断是不是同一篇。"""
    parts = urlsplit(url.strip())
    query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith(TRACKING_PREFIXES)
    ]
    return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path, urlencode(query), ""))


def make_uid(url: str) -> str:
    return hashlib.sha1(canonical_url(url).encode("utf-8")).hexdigest()


def http_get(url: str, timeout: int = 25, retries: int = 2) -> requests.Response:
    last_reason = "未知错误"
    for attempt in range(retries + 1):
        try:
            resp = SESSION.get(url, timeout=timeout)
            if resp.status_code >= 400:
                raise FetchError(f"网站返回错误（状态码 {resp.status_code}）")
            return resp
        except FetchError:
            raise
        except requests.exceptions.SSLError:
            last_reason = "网站证书异常，无法安全连接"
        except requests.exceptions.Timeout:
            last_reason = "网站响应超时"
        except requests.exceptions.ConnectionError:
            last_reason = "打不开网站，请检查网络连接"
        except requests.exceptions.MissingSchema:
            last_reason = "网址格式不对，需要以 http:// 或 https:// 开头"
        except requests.exceptions.RequestException as exc:
            last_reason = f"抓取失败（{type(exc).__name__}）"
        if attempt < retries:
            time.sleep(1.2 * (attempt + 1))

    raise FetchError(last_reason)


def _parse_pub_date(raw: str | None) -> str:
    """把 RSS 的英文时间转成本地时间；失败返回空串。"""
    if not raw:
        return ""
    try:
        dt = parsedate_to_datetime(raw.strip())
        if dt.tzinfo is not None:
            dt = dt.astimezone()
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return ""


def parse_rss(data: bytes, source: Source, fetched_at: str | None = None) -> list[Article]:
    fetched_at = fetched_at or now_text()
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise FetchError("新闻源返回的内容看不懂，可能网站改版了") from exc

    items = root.findall(".//item")
    if not items:
        raise FetchError("新闻源里没有找到新闻条目，可能网站改版了")

    result: list[Article] = []
    seen: set[str] = set()
    for item in items:
        title = _clean_text(item.findtext("title"))
        link = (item.findtext("link") or "").strip()
        if not title or not link:
            continue
        uid = make_uid(link)
        if uid in seen:
            continue
        seen.add(uid)
        result.append(
            Article(
                uid=uid,
                source_id=source.id,
                source_name=source.name,
                url=link,
                title=title,
                summary=_clean_text(item.findtext("description"), limit=600),
                lang=source.lang,
                published_at=_parse_pub_date(item.findtext("pubDate")),
                fetched_at=fetched_at,
            )
        )
    if not result:
        raise FetchError("新闻源解析后没有任何有效条目")
    return result


ARTICLE_HREF_RE = re.compile(r"/t(20\d{6})_\d+\.html$")

# Phys.org 的古生物标签订阅更新很慢（常年停在旧日期），
# 额外从综合主订阅里按关键词挑出古生物相关的新文章作为补充。
PHYS_MAIN_FEED = "https://phys.org/rss-feed/"
PHYS_HIT_RE = re.compile(
    r"paleontolog|fossil|dinosaur|hominin|neanderthal|mammoth|cretaceous|"
    r"jurassic|triassic|permian|cambrian|ancient dna|archaeolog",
    re.I,
)
PHYS_SKIP_RE = re.compile(r"fossil fuels?|decarbon|emissions?", re.I)


def _html_doc(data: bytes | str):
    """按页面声明的编码解析；没声明时依次试 UTF-8、GB18030。"""
    if isinstance(data, bytes):
        head = data[:4096].decode("ascii", "ignore").lower()
        if "charset=" not in head:
            for encoding in ("utf-8", "gb18030"):
                try:
                    return lxml_html.fromstring(data.decode(encoding))
                except UnicodeDecodeError:
                    continue
    return lxml_html.fromstring(data)


def parse_ivpp(
    data: bytes,
    source: Source,
    page_url: str,
    fetched_at: str | None = None,
) -> list[Article]:
    fetched_at = fetched_at or now_text()
    try:
        doc = _html_doc(data)
    except Exception as exc:  # lxml 解析失败
        raise FetchError("新闻列表页解析失败，可能网站改版了") from exc

    result: list[Article] = []
    seen: set[str] = set()
    for a in doc.xpath("//a[@href]"):
        href = (a.get("href") or "").strip()
        match = ARTICLE_HREF_RE.search(href)
        if not match:
            continue
        title = _clean_text(a.text_content())
        if len(title) < 6:
            continue
        url = urljoin(page_url, href)
        uid = make_uid(url)
        if uid in seen:
            continue
        seen.add(uid)
        day = match.group(1)
        published = f"{day[:4]}-{day[4:6]}-{day[6:8]} 00:00:00"
        result.append(
            Article(
                uid=uid,
                source_id=source.id,
                source_name=source.name,
                url=url,
                title=title,
                summary="",
                lang=source.lang,
                published_at=published,
                fetched_at=fetched_at,
            )
        )
    if not result:
        raise FetchError("列表页里没有找到文章链接，可能网站改版了")
    return result


def fetch_ivpp(source: Source) -> list[Article]:
    """科研进展栏目前两页，共约 30 条。"""
    pages = [source.url, urljoin(source.url, "index_1.html")]
    fetched_at = now_text()
    all_items: list[Article] = []
    errors: list[str] = []
    for i, page_url in enumerate(pages):
        if i:
            time.sleep(1.5)
        try:
            resp = http_get(page_url)
            all_items.extend(parse_ivpp(resp.content, source, page_url, fetched_at))
        except FetchError as exc:
            errors.append(str(exc))
    if not all_items:
        raise FetchError(errors[0] if errors else "没有抓到任何文章")
    return all_items


def phys_relevant(article: Article) -> bool:
    """判断 Phys.org 综合新闻是否属于古生物话题。"""
    blob = f"{article.title} {article.summary}"
    return bool(PHYS_HIT_RE.search(blob)) and not PHYS_SKIP_RE.search(blob)


def fetch_phys(source: Source) -> list[Article]:
    """标签源全量 + 综合主订阅里的古生物新闻，合并去重。"""
    merged: dict[str, Article] = {}
    for article in parse_rss(http_get(source.url).content, source):
        merged[article.uid] = article

    time.sleep(1.5)
    try:
        extra = parse_rss(http_get(PHYS_MAIN_FEED).content, source)
    except FetchError:
        extra = []
    for article in extra:
        if article.uid not in merged and phys_relevant(article):
            merged[article.uid] = article

    if not merged:
        raise FetchError("没有抓到任何文章")
    return list(merged.values())


def fetch_source(source: Source) -> list[Article]:
    if source.id == "phys":
        return fetch_phys(source)
    if source.kind == "rss":
        return parse_rss(http_get(source.url).content, source)
    if source.kind == "ivpp":
        return fetch_ivpp(source)
    raise FetchError(f"暂不支持的新闻源类型：{source.kind}")
