# -*- coding: utf-8 -*-
"""正文提取：给一篇新闻的 URL 返回可读的纯文本正文。

策略：
- 每个源先用最准确的 XPath 找正文节点，找到后把里面的 p 拼成段落
- 找不到节点或节点太短（< 200 字），回退到通用正文启发式（抓最长的段落节点）
- Phys.org 当前被全站 403 拦截，跳过正文抓取（用 RSS 摘要即可）
"""

from __future__ import annotations

import html as html_lib
import re
from urllib.parse import urlparse

from lxml import html as lxml_html

from .fetcher import FetchError, http_get


def _source_from_url(url: str) -> str:
    host = urlparse(url).netloc.lower()
    if "ivpp.cas.cn" in host:
        return "ivpp"
    if "sciencedaily.com" in host:
        return "sciencedaily"
    if "phys.org" in host:
        return "phys"
    return "unknown"


STRIP_TAGS = {"script", "style", "nav", "header", "footer", "aside", "form",
              "noscript", "iframe", "svg", "canvas"}


def _clean_tree(node) -> None:
    for bad in node.xpath(".//script | .//style | .//nav | .//header | .//footer |"
                           ".//aside | .//form | .//noscript | .//iframe | .//svg"):
        bad.getparent().remove(bad)


def _join_paragraphs(node) -> str:
    """把节点内所有 p / li / h4 / blockquote 拼成按段落分隔的纯文本。

    故意不采 h1/h2/h3——这些通常是文章主标题或子标题，我们已经单独显示了。
    """
    parts: list[str] = []
    for tag in ("p", "li", "h4", "blockquote"):
        for el in node.xpath(f".//{tag}"):
            text = re.sub(r"\s+", " ", html_lib.unescape(el.text_content() or "")).strip()
            if len(text) >= 8:
                parts.append(text)
    return "\n\n".join(parts).strip()


def _extract_ivpp(doc) -> str:
    # 最准确：row temp02-wrap-content（含文章标题 + h2 + 日期来源 + p 正文）
    nodes = doc.xpath("//div[contains(@class,'temp02-wrap-content')]")
    if not nodes:
        nodes = doc.xpath("//div[contains(@class,'TRS_Editor')]")
    if not nodes:
        nodes = doc.xpath("//div[contains(@class,'content')]")
    for node in nodes:
        _clean_tree(node)
        # 去掉导航条：以"首页"开头的段落和"发表日期"开头的段落
        paragraphs = _join_paragraphs(node).split("\n\n")
        cleaned = []
        for p in paragraphs:
            if p.startswith("首页") and ">>" in p:
                continue
            if p.startswith("发表日期"):
                continue
            cleaned.append(p)
        text = "\n\n".join(cleaned)
        if len(text) >= 200:
            return text
    return ""


def _extract_sciencedaily(doc) -> str:
    nodes = doc.xpath("//div[@id='story_text']")
    if nodes:
        _clean_tree(nodes[0])
        text = _join_paragraphs(nodes[0])
        # 末尾常有 Story Source / Related Stories，截断到第一个 "Story Source"
        cut = text.find("\n\nStory Source")
        if cut > 100:
            text = text[:cut]
        return text
    return ""


def _extract_phys(doc) -> str:
    # 当前被全站 403 拦截，保留结构不填内容
    nodes = doc.xpath("//div[@itemprop='articleBody'] | //div[contains(@class,'articleContent')] | //article")
    for node in nodes:
        _clean_tree(node)
        text = _join_paragraphs(node)
        if len(text) >= 200:
            return text
    return ""


EXTRACTORS = {
    "ivpp": _extract_ivpp,
    "sciencedaily": _extract_sciencedaily,
    "phys": _extract_phys,
}


def fetch_body(url: str, timeout: int = 25) -> tuple[str, str]:
    """(source_id, body_text)。抓不到或不够长时 body_text 返回空串。"""
    source_id = _source_from_url(url)
    if source_id == "phys":
        # Phys.org 目前全站 403，不硬抓
        return source_id, ""

    try:
        resp = http_get(url, timeout=timeout)
    except FetchError:
        return source_id, ""

    try:
        doc = lxml_html.fromstring(resp.content)
    except Exception:
        return source_id, ""

    extractor = EXTRACTORS.get(source_id)
    body = extractor(doc) if extractor else ""

    # 通用启发式兜底：找最长的 div.content
    if not body:
        candidates = []
        for n in doc.xpath("//div"):
            did = (n.get("id") or "").lower()
            cls = (n.get("class") or "").lower()
            if any(x in did for x in ("body", "content", "story", "article")) or \
               any(x in cls for x in ("body", "content", "story", "article")):
                _clean_tree(n)
                t = _join_paragraphs(n)
                if len(t) > 400:
                    candidates.append((len(t), t))
        if candidates:
            body = sorted(candidates)[-1][1]

    return source_id, body
