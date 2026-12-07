# -*- coding: utf-8 -*-
"""数据目录与文件位置。

默认放在 %APPDATA%\\古生物简报，避免在桌面堆文件。
测试或便携使用时可用环境变量 PB_DATA_DIR 指定别的目录。
"""

from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "古生物简报"


def data_dir() -> Path:
    custom = os.environ.get("PB_DATA_DIR")
    if custom:
        p = Path(custom)
    else:
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        p = Path(base) / APP_NAME
    p.mkdir(parents=True, exist_ok=True)
    return p


def db_path() -> Path:
    return data_dir() / "news.db"


def export_dir() -> Path:
    """每日简报导出位置：桌面\\古生物简报。"""
    desktop = Path.home() / "Desktop"
    p = desktop / APP_NAME
    p.mkdir(parents=True, exist_ok=True)
    return p
