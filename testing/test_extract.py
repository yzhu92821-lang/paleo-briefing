# -*- coding: utf-8 -*-
"""正文提取的单元测试：用固定 HTML 样本，不访问网络。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pbnews.extract import _extract_ivpp, _extract_sciencedaily, _source_from_url
from lxml import html as lh


IVPP_HTML = (
    """<html><head><meta charset="utf-8"></head><body>
<div class="content pt15">
  <div class="nav">首页 >> 科研进展</div>
  <div class="date">发表日期：2026-11-18 来源：中科院</div>
  <h2>古麟研究揭示演化趋势</h2>
  <p>古麟（Palaeotragus）是晚中新世欧亚大陆常见的长颈鹿科动物，化石广布于巴尔干半岛至中国北方地区。长期以来，中国晚中新世古麟主要被分为小齿古麟和腔额古麟相似种两个类群，但两者的鉴定特征较为模糊不清。近日，中国科学院古脊椎动物与古人类研究所最新研究提出了第三种可能。</p>
  <p>研究团队基于高精度 CT 扫描数据，从头骨内部结构、牙齿形态、肢骨比例以及内耳迷路形态学四个角度，对这三个类群进行了详细对比。研究结果发表在国际权威古生物学期刊《Palaeontology》上，引发了国内外同行的广泛关注和讨论，被认为对长颈鹿科的起源与演化研究具有重要参考价值。</p>
  <p>研究还指出，晚中新世晚期全球气候变化可能是导致古麟类群分化的重要外部驱动因素。</p>
</div>
</body></html>"""
).encode("utf-8")

SCIDAILED_HTML = (
    """<html><body>
<div id="story_text" class="hyphenate">
  <p>A mysterious skeleton was found in a Roman sarcophagus at Westminster Abbey.</p>
  <p>The skeleton has puzzled archaeologists for more than 150 years.</p>
  <p>New dating evidence may finally solve the mystery.</p>
</div>
<div id="story_source">Story Source: Materials provided by Taylor &amp; Francis.</div>
<div class="yamm-content hyphenate">View all the latest top news...</div>
</body></html>"""
).encode("utf-8")


def test_extract_ivpp_strips_nav_and_date():
    doc = lh.fromstring(IVPP_HTML)
    text = _extract_ivpp(doc)
    # 导航条和日期不应该出现在正文
    assert "首页" not in text
    assert "发表日期" not in text
    # 两段正文都在
    assert "古麟（Palaeotragus）是晚中新世" in text
    assert "最新研究提出了第三种可能" in text
    # 中文标题不应混入正文（标题在 h2，我们用 p/li 采集）
    assert "古麟研究揭示演化趋势" not in text


def test_extract_sciencedaily_strips_source_box_and_nav():
    doc = lh.fromstring(SCIDAILED_HTML)
    text = _extract_sciencedaily(doc)
    assert "skeleton" in text
    assert "puzzled archaeologists" in text
    # story_source 和底部导航被截断
    assert "Story Source" not in text
    assert "View all the latest top news" not in text


def test_source_detection_in_fetch_body():
    assert _source_from_url("http://www.ivpp.cas.cn/xwdt/kyjz/202611/t20261118_8311399.html") == "ivpp"
    assert _source_from_url("https://www.sciencedaily.com/releases/2026/11/261119194553.htm") == "sciencedaily"
    assert _source_from_url("https://phys.org/news/2025-02-skull-discovery-reveals-apex-leopard.html") == "phys"
    assert _source_from_url("https://example.com/random") == "unknown"
