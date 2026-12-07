# -*- coding: utf-8 -*-
"""中英翻译：MyMemory 免费接口 + 本地缓存。

- 接口：https://api.mymemory.translated.net/get?q=...&langpair=en|zh-CN
- 限制：免费额度每日约 10 MB，每秒 1 次请求；本模块内部加了速率限制
- 缓存：同一文本只译一次，结果存 SQLite；下次直接读缓存
- 失败兜底：译不出来就返回空串，调用方自己决定怎么处理
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from .paths import data_dir

UA = {"User-Agent": "Mozilla/5.0 PaleoBrief/1.0 (news reader client)"}

# 速率：两次请求之间至少隔这么多秒
MIN_INTERVAL = 1.1
_lock = threading.Lock()
_last_call = 0.0


def _cache_path() -> Path:
    p = data_dir() / "translate_cache.db"
    return p


def _ensure_cache() -> sqlite3.Connection:
    conn = sqlite3.connect(str(_cache_path()))
    conn.execute("PRAGMA journal_mode=DELETE")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS translations (
            key TEXT PRIMARY KEY,
            source TEXT NOT NULL,
            target TEXT NOT NULL,
            text   TEXT NOT NULL,
            ts     INTEGER NOT NULL
        )
        """
    )
    conn.commit()
    return conn


def _key(text: str, src: str, dst: str) -> str:
    raw = f"{src}|{dst}|{text}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def translate(text: str, src: str = "en", dst: str = "zh-CN", max_chars: int = 6000) -> str:
    """翻译一段文本，结果已去缓存。失败或空串返回空串。"""
    if not text or not text.strip():
        return ""
    text = text.strip()
    if len(text) > max_chars:
        text = text[:max_chars].rstrip() + "…"

    conn = _ensure_cache()
    k = _key(text, src, dst)
    row = conn.execute("SELECT target FROM translations WHERE key = ?", (k,)).fetchone()
    if row:
        return row[0]

    # 速率限制
    global _last_call
    with _lock:
        elapsed = time.time() - _last_call
        if elapsed < MIN_INTERVAL:
            time.sleep(MIN_INTERVAL - elapsed)
        _last_call = time.time()

    url = (
        "https://api.mymemory.translated.net/get"
        f"?q={urllib.parse.quote(text)}&langpair={src}|{urllib.parse.quote(dst)}"
    )
    try:
        resp = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=25)
        data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return ""

    # MyMemory 可能返回配额耗尽或接口异常
    response = data.get("responseData") or {}
    translated = response.get("translatedText") or ""
    status = response.get("responseStatus")
    if status and status != 200 and status != "200":
        # 接口非 200 表示译失败；不缓存失败结果，等下一次重试
        return ""
    if not translated:
        return ""

    conn.execute(
        "INSERT OR REPLACE INTO translations(key, source, target, text, ts) VALUES(?, ?, ?, ?, ?)",
        (k, text, translated, f"{src}|{dst}", int(time.time())),
    )
    conn.commit()
    return translated


def translate_batch(paragraphs: list[str], src: str = "en", dst: str = "zh-CN") -> list[str]:
    """按段落批量翻译，段落之间各用一条请求（速率限制自动生效）。"""
    results: list[str] = []
    for p in paragraphs:
        if not p.strip():
            results.append("")
            continue
        results.append(translate(p, src, dst))
    return results
