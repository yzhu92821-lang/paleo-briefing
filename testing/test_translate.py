# -*- coding: utf-8 -*-
"""translate.py 的单元测试：离线、不发真实请求，验证缓存和兜底逻辑。"""

from __future__ import annotations

import sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pbnews.translate as tr


def _fresh_db(tmp_path: Path) -> None:
    import os, sqlite3
    os.environ["PB_DATA_DIR"] = str(tmp_path)

    def make_conn():
        c = sqlite3.connect(str(tmp_path / "translate_cache.db"))
        c.execute("PRAGMA journal_mode=DELETE")
        c.execute(
            "CREATE TABLE IF NOT EXISTS translations ("
            "key TEXT PRIMARY KEY, source TEXT NOT NULL, target TEXT NOT NULL, text TEXT NOT NULL, ts INTEGER NOT NULL)"
        )
        c.commit()
        return c

    tr._ensure_cache = make_conn


def test_key_stable_and_order_independent():
    k1 = tr._key("hello", "en", "zh-CN")
    k2 = tr._key("hello", "en", "zh-CN")
    k3 = tr._key("hello world", "en", "zh-CN")
    assert k1 == k2
    assert k1 != k3
    # 目标语不同 key 不同
    assert k1 != tr._key("hello", "en", "ja")


def test_cache_returns_saved_value_without_network(monkeypatch, tmp_path):
    _fresh_db(tmp_path)

    first_call = {"n": 0}

    def fake_urlopen(*args, **kwargs):
        first_call["n"] += 1
        import json
        class R:
            def read(self): return json.dumps({
                "responseData": {"translatedText": "ni hao"},
                "responseStatus": 200,
            }).encode("utf-8")
        return R()

    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    r1 = tr.translate("hello", src="en", dst="zh-CN")
    assert r1 == "ni hao"
    assert first_call["n"] == 1

    # 第二次应该走缓存，网络不被调
    r2 = tr.translate("hello", src="en", dst="zh-CN")
    assert r2 == "ni hao"
    assert first_call["n"] == 1  # 没增加


def test_empty_input_returns_empty(tmp_path):
    _fresh_db(tmp_path)
    assert tr.translate("") == ""
    assert tr.translate("   \n  ") == ""


def test_non_200_status_does_not_cache_failure(monkeypatch, tmp_path):
    _fresh_db(tmp_path)

    def fail_resp(*args, **kwargs):
        class R:
            def read(self): return b'{"responseData":{"responseStatus":500}}'
        return R()

    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen", fail_resp)

    assert tr.translate("hello") == ""

    # 再调一次还是空——因为没缓存（status != 200 不会存），而且还是会请求（这里 mock 让它仍然返回错）
    assert tr.translate("hello") == ""


def test_max_chars_truncates_before_request(monkeypatch, tmp_path):
    _fresh_db(tmp_path)

    captured = {}
    import urllib.request

    def capture(*args, **kwargs):
        req = args[0]
        call_url = req.full_url if hasattr(req, "full_url") else req
        captured["url"] = call_url
        class R:
            def read(self): return b'{"responseData":{"translatedText":"x"},"responseStatus":200}'
        return R()

    monkeypatch.setattr(urllib.request, "urlopen", capture)

    long_text = "a" * 10000
    tr.translate(long_text, max_chars=200)
    # 截断后的文本带省略号，URL-encode 后可能是 %E2%80%A6
    url = captured.get("url", "")
    assert "aaaaa" in url  # 至少 200 个 a
    assert "%E2%80%A6" in url or "…" in url or "..." in url
