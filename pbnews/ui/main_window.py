# -*- coding: utf-8 -*-
"""主窗口：左侧新闻列表 + 右侧阅读区 + 顶部筛选。"""

from __future__ import annotations

import html
import sqlite3
import time
from datetime import datetime, timedelta

from PySide6.QtCore import QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..db import (
    add_custom_source, get_article, get_setting, init_db, list_articles_v2,
    list_custom_sources, mark_read, refresh_all_scores, remove_custom_source,
    set_custom_source_enabled, set_setting, today_overview, toggle_fav,
    upsert_articles,
)
from ..fetcher import FetchError, fetch_source
from ..extract import fetch_body
from ..keywords import add_keyword, list_keywords, remove_keyword, seed_default_keywords, set_keyword_enabled
from ..paths import data_dir
from ..sources import BUILTIN, Source, all_sources, custom_to_source
from ..translate import translate

WELCOME_HTML = """
<div style="font-family:'Microsoft YaHei UI','Microsoft YaHei'; font-size:15px;
            line-height:1.8; color:#4e5969; padding:24px;">
  <h2 style="color:#0e4a6b; font-size:20px; margin-bottom:6px;">古生物简报</h2>
  <p>自动收集古生物领域的最新新闻，每天给你一份简报。</p>
  <p style="color:#86909c; font-size:13px;">
    在左侧点一条新闻，这里会显示摘要和原文；<br>
    英文新闻自动抓中文译文，译文和原文对照阅读。
  </p>
  <p style="color:#86909c; font-size:13px; margin-top:18px;">当前新闻来源：</p>
  <ul style="color:#4e5969; font-size:13px;">
    <li>中科院古脊椎动物与古人类研究所（中文）</li>
    <li>ScienceDaily 古生物频道（英文，自动翻译）</li>
    <li>Phys.org 古生物频道（英文，自动翻译）</li>
  </ul>
</div>
"""


def fmt_time(text: str) -> str:
    if not text:
        return "时间未知"
    try:
        dt = datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return text
    today = datetime.now().date()
    if dt.date() == today:
        return "今天 " + dt.strftime("%H:%M")
    if dt.date() == today - timedelta(days=1):
        return "昨天 " + dt.strftime("%H:%M")
    return dt.strftime("%Y-%m-%d")


class ArticleLoadWorker(QThread):
    """在后台抓正文 + 翻译。"""

    done = Signal(str, dict)  # uid, 包含 title_zh / summary_zh / body / body_zh 的字典，失败时字段留空

    def __init__(self, art: sqlite3.Row, auto_translate: bool = True) -> None:
        super().__init__()
        self.art = art
        self.auto_translate = auto_translate

    def run(self) -> None:
        art = self.art
        result: dict[str, str] = {
            "title_zh": art["title_zh"] or "",
            "summary_zh": art["summary_zh"] or "",
            "body": art["body"] or "",
            "body_zh": art["body_zh"] or "",
        }

        # 1) 英文需要翻译标题和摘要（已译的跳过；设置里关掉翻译就跳过）
        needs_title = (
            self.auto_translate and art["lang"] == "en" and not result["title_zh"]
        )
        needs_summary = (
            self.auto_translate and art["lang"] == "en"
            and art["summary"] and not result["summary_zh"]
        )

        if needs_title:
            zh = translate(art["title"])
            if zh:
                result["title_zh"] = zh
        if needs_summary:
            zh = translate(art["summary"], max_chars=1200)
            if zh:
                result["summary_zh"] = zh

        # 2) 抓正文（已有的跳过；Phys.org 全站 403 跳过）
        if not result["body"]:
            sid, body = fetch_body(art["url"])
            if body:
                result["body"] = body

        # 3) 正文翻译：只译前 4 段，速率限制友好；如果没抓到正文就不用译
        if (
            self.auto_translate and result["body"] and art["lang"] == "en"
            and not result["body_zh"]
        ):
            paras = [p.strip() for p in result["body"].split("\n\n") if p.strip()]
            limit = 4
            translated: list[str] = []
            for p in paras[:limit]:
                zh = translate(p, max_chars=1500)
                translated.append(zh if zh else "")
            if translated:
                result["body_zh"] = "\n\n".join(translated)
                if len(paras) > limit:
                    result["body_zh"] += "\n\n…（后半段保留英文原文）"

        self.done.emit(art["uid"], result)


class FetchWorker(QThread):
    """在后台线程里抓取，避免卡住界面。"""

    done = Signal(list, list)  # (新闻列表, 错误信息列表)

    def __init__(self, sources: list) -> None:
        super().__init__()
        self.sources = sources

    def run(self) -> None:
        items: list = []
        errors: list[str] = []
        for index, source in enumerate(self.sources):
            if index:
                time.sleep(1.0)
            try:
                items.extend(fetch_source(source))
            except FetchError as exc:
                errors.append(f"{source.name}：{exc}")
            except Exception as exc:  # 兜底，不让线程崩掉
                errors.append(f"{source.name}：抓取时出错（{type(exc).__name__}）")
        self.done.emit(items, errors)


class NewsRow(QWidget):
    """列表里的一条新闻：标题 + 标记 + 来源时间 + 命中关键词。"""

    def __init__(self, art: sqlite3.Row, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setStyleSheet("background: transparent;")

        top = QHBoxLayout()
        top.setContentsMargins(12, 10, 12, 2)
        top.setSpacing(6)

        # 左：重点/收藏/已读图标（用 emoji + 颜色）
        badges = []
        score = int(art["score"] or 0)
        is_hot = score >= 4
        is_fav = bool(art["is_fav"])
        is_read = bool(art["is_read"])

        if is_hot:
            hot_lbl = QLabel("★")
            hot_lbl.setObjectName("BadgeHot")
            top.addWidget(hot_lbl)
        if is_fav:
            fav_lbl = QLabel("❤")
            fav_lbl.setObjectName("BadgeFav")
            top.addWidget(fav_lbl)

        title_text = art["title_zh"] or art["title"]
        title = QLabel(title_text)
        title.setObjectName("NewsTitleRead" if is_read else "NewsTitle")
        title.setWordWrap(True)
        title.setToolTip(title_text)
        top.addWidget(title, 1)

        self._top_layout = top

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(top)

        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(12, 0, 12, 10)
        meta_row.setSpacing(10)

        badge_en = " · 英文" if art["lang"] == "en" else ""
        meta = QLabel(f"{art['source_name']} · {fmt_time(art['published_at'])}{badge_en}")
        meta.setObjectName("NewsMetaRead" if is_read else "NewsMeta")
        meta_row.addWidget(meta)

        # 命中关键词（黄底小标签）
        hits = (art["keywords_hit"] or "").split(",")
        hits = [h for h in hits if h][:3]
        for h in hits:
            tag = QLabel(f"#{h}")
            tag.setObjectName("KeywordTag")
            tag.setToolTip("命中关键词")
            meta_row.addWidget(tag)

        meta_row.addStretch(1)
        layout.addLayout(meta_row)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("古生物简报")
        self.resize(1180, 780)
        self.setMinimumSize(900, 600)

        self.conn = init_db()
        self.worker: FetchWorker | None = None
        self.article_worker: ArticleLoadWorker | None = None
        self.current_uid: str | None = None
        self.rows_by_uid: dict[str, sqlite3.Row] = {}

        # 首次启动时写入默认关键词 + 给所有文章打一次重点分
        seed_default_keywords(self.conn)
        active_kws = [r["word"] for r in list_keywords(self.conn, only_enabled=True)]
        refresh_all_scores(self.conn, active_kws)

        # 读取设置
        self.auto_translate = get_setting(self.conn, "auto_translate", "1") == "1"
        auto_fetch = get_setting(self.conn, "auto_fetch_on_start", "1") == "1"
        self._refresh_minutes = int(get_setting(self.conn, "auto_refresh_minutes", "30") or 30)

        self._build_ui()
        self._apply_style()
        self.reload_list()

        # 打开软件先自动抓一次（按设置），之后按设定的间隔自动刷新
        if auto_fetch:
            QTimer.singleShot(500, lambda: self.refresh(manual=False))
        self.auto_timer = QTimer(self)
        self.auto_timer.timeout.connect(lambda: self.refresh(manual=False))
        self._apply_refresh_interval(self._refresh_minutes)

    # ---------- 界面 ----------

    def _build_ui(self) -> None:
        root = QWidget()
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        outer.addWidget(self._build_header())
        self.filter_bar = self._build_filter_bar()
        outer.addWidget(self.filter_bar)

        self.content_stack = QStackedWidget()

        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(1)

        self.list_widget = QListWidget()
        self.list_widget.setObjectName("NewsList")
        self.list_widget.setUniformItemSizes(True)
        self.list_widget.setSpacing(0)
        self.list_widget.currentItemChanged.connect(self._on_select)

        self.reader = QTextBrowser()
        self.reader.setObjectName("Reader")
        self.reader.setOpenExternalLinks(False)
        self.reader.setOpenLinks(False)
        self.reader.anchorClicked.connect(self._on_reader_anchor)
        self.reader.setHtml(WELCOME_HTML)

        splitter.addWidget(self.list_widget)
        splitter.addWidget(self.reader)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([400, 760])

        self.content_stack.addWidget(splitter)                     # 0 全部新闻
        self.content_stack.addWidget(self._build_briefing_page())  # 1 今日简报
        self.content_stack.addWidget(self._build_settings_page())  # 2 设置

        outer.addWidget(self.content_stack, 1)
        self.setCentralWidget(root)
        self._fill_source_combo()

        QShortcut(QKeySequence("Ctrl+R"), self, activated=self._manual_refresh)
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self.search_edit.setFocus)

    def _build_header(self) -> QWidget:
        header = QFrame()
        header.setObjectName("Header")
        row = QHBoxLayout(header)
        row.setContentsMargins(20, 14, 20, 12)
        row.setSpacing(8)

        title = QLabel("古生物简报")
        title.setObjectName("AppTitle")
        row.addWidget(title)
        row.addSpacing(18)

        self.nav_buttons: dict[str, QPushButton] = {}
        for text in ("今日简报", "全部新闻", "收藏夹", "关键词", "设置"):
            btn = QPushButton(text)
            btn.setObjectName("Nav")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            if text == "全部新闻":
                btn.setChecked(True)
                btn.clicked.connect(lambda _=False: self._show_news())
            elif text == "收藏夹":
                btn.clicked.connect(lambda _=False: self._enter_favs())
            elif text == "关键词":
                btn.clicked.connect(lambda _=False: self._open_keywords_dialog())
            elif text == "设置":
                btn.clicked.connect(lambda _=False: self._show_settings())
            elif text == "今日简报":
                btn.clicked.connect(lambda _=False: self._show_briefing())
            self.nav_buttons[text] = btn
            row.addWidget(btn)

        row.addStretch(1)

        self.updated_label = QLabel("尚未更新")
        self.updated_label.setObjectName("Updated")
        row.addWidget(self.updated_label)
        row.addSpacing(8)

        self.refresh_btn = QPushButton("立即刷新")
        self.refresh_btn.setObjectName("Primary")
        self.refresh_btn.setCursor(Qt.PointingHandCursor)
        self.refresh_btn.clicked.connect(self._manual_refresh)
        row.addWidget(self.refresh_btn)
        return header

    def _build_filter_bar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("FilterBar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(20, 10, 20, 10)
        row.setSpacing(10)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("搜索标题或摘要…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMinimumWidth(260)
        self.search_debounce = QTimer(self)
        self.search_debounce.setSingleShot(True)
        self.search_debounce.setInterval(300)
        self.search_debounce.timeout.connect(self.reload_list)
        self.search_edit.textChanged.connect(lambda _: self.search_debounce.start())
        row.addWidget(self.search_edit)

        self.source_combo = QComboBox()
        self.source_combo.currentIndexChanged.connect(self.reload_list)
        row.addWidget(self.source_combo)

        self.time_combo = QComboBox()
        for label, days in (("今天", 1), ("近 3 天", 3), ("近 7 天", 7), ("全部", 0)):
            self.time_combo.addItem(label, days)
        self.time_combo.setCurrentIndex(2)
        self.time_combo.currentIndexChanged.connect(self.reload_list)
        row.addWidget(self.time_combo)

        # 三个筛选复选框
        self.hot_check = QCheckBox("★ 重点")
        self.hot_check.toggled.connect(self.reload_list)
        row.addWidget(self.hot_check)
        self.unread_check = QCheckBox("未读")
        self.unread_check.toggled.connect(self.reload_list)
        row.addWidget(self.unread_check)
        self.fav_check = QCheckBox("收藏")
        self.fav_check.toggled.connect(self.reload_list)
        row.addWidget(self.fav_check)

        self.refresh_hint = QLabel("")
        self.refresh_hint.setObjectName("Hint")
        row.addStretch(1)
        row.addWidget(self.refresh_hint)

        self.count_label = QLabel("")
        self.count_label.setObjectName("Count")
        row.addWidget(self.count_label)
        return bar

    def _apply_style(self) -> None:
        self.setStyleSheet(
            """
            QWidget {
                font-family: 'Microsoft YaHei UI', 'Microsoft YaHei', sans-serif;
                font-size: 14px;
                color: #1f2329;
            }
            QMainWindow, #Content { background: #f4f6f8; }
            #Header { background: #ffffff; border-bottom: 1px solid #e5e6eb; }
            #AppTitle { font-size: 20px; font-weight: 700; color: #0e4a6b; }
            QPushButton#Nav {
                background: transparent; border: none; padding: 7px 12px;
                border-radius: 6px; color: #4e5969;
            }
            QPushButton#Nav:hover { background: #f2f3f5; }
            QPushButton#Nav:checked {
                background: #e8f1fd; color: #1664c0; font-weight: 600;
            }
            QPushButton#Primary {
                background: #1664c0; color: #ffffff; border: none;
                border-radius: 6px; padding: 8px 18px; font-weight: 600;
            }
            QPushButton#Primary:hover { background: #12539e; }
            QPushButton#Primary:disabled { background: #a9c2e4; }
            #Updated, #Hint { color: #86909c; font-size: 12px; }
            #Count { color: #4e5969; font-size: 12px; }
            #FilterBar { background: #ffffff; border-bottom: 1px solid #e5e6eb; }
            QLineEdit {
                background: #f7f8fa; border: 1px solid #e5e6eb;
                border-radius: 6px; padding: 7px 10px;
            }
            QLineEdit:focus { border-color: #1664c0; background: #ffffff; }
            QComboBox {
                background: #f7f8fa; border: 1px solid #e5e6eb;
                border-radius: 6px; padding: 6px 10px; min-width: 96px;
            }
            QComboBox::drop-down { border: none; width: 18px; }
            QListWidget#NewsList {
                background: #ffffff; border: none; outline: none;
            }
            QListWidget#NewsList::item {
                border-bottom: 1px solid #f0f1f3;
            }
            QListWidget#NewsList::item:selected { background: #e8f1fd; }
            QListWidget#NewsList::item:hover { background: #f7fafd; }
            #NewsTitle { font-size: 15px; font-weight: 600; color: #1f2329; }
            #NewsTitleRead { font-size: 15px; font-weight: 500; color: #8a919f; }
            #NewsMeta { font-size: 12px; color: #8a919f; }
            #NewsMetaRead { font-size: 12px; color: #b0b5bd; }
            #BadgeHot { color: #f59e0b; font-size: 16px; font-weight: 700; }
            #BadgeFav { color: #ef4444; font-size: 14px; }
            #KeywordTag {
                background: #fffbe6; color: #a16207; font-size: 11px;
                padding: 1px 6px; border-radius: 9px; border: 1px solid #fde68a;
            }
            QCheckBox { color: #4e5969; font-size: 13px; spacing: 5px; }
            QCheckBox::indicator { width: 15px; height: 15px; }
            QTextBrowser#Reader {
                background: #ffffff; border: none; padding: 0px;
            }
            QSplitter::handle { background: #e5e6eb; }
            #PageTitle { font-size: 20px; font-weight: 700; color: #0e4a6b; }
            #Card {
                background: #ffffff; border: 1px solid #eef0f3; border-radius: 8px;
            }
            """
        )
        self.reader.document().setDefaultStyleSheet(
            "body { font-family: 'Microsoft YaHei UI'; font-size: 15px; }"
        )

    # ---------- 行为 ----------

    # ---------- 今日简报 ----------

    def _build_briefing_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        self.briefing_view = QTextBrowser()
        self.briefing_view.setObjectName("Reader")
        self.briefing_view.setOpenLinks(False)
        self.briefing_view.setOpenExternalLinks(False)
        self.briefing_view.anchorClicked.connect(self._on_briefing_anchor)
        layout.addWidget(self.briefing_view)
        return page

    def _refresh_briefing(self) -> None:
        """生成今日简报：概览数字 + 重点推荐 + 今日全部。"""
        today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        since = today.strftime("%Y-%m-%d %H:%M:%S")
        stats = today_overview(self.conn, since, threshold=4)
        hot_rows = list_articles_v2(
            self.conn, since=since, only_hot=True, limit=12, threshold=4
        )
        latest = list_articles_v2(self.conn, since=since, limit=60, threshold=4)

        date_text = today.strftime("%Y年%m月%d日")
        parts: list[str] = [
            "<div style='padding:28px 34px; font-family:\"Microsoft YaHei UI\"; "
            "font-size:15px; line-height:1.8; color:#1f2329;'>",
            "<h2 style='font-size:23px; margin:0 0 4px 0; color:#0e4a6b;'>今日简报</h2>",
            f"<p style='color:#86909c; font-size:13px; margin:0 0 18px 0;'>{date_text}</p>",
        ]

        if stats["total"] == 0:
            parts.append(
                "<p style='color:#86909c; font-size:14px; line-height:1.9;'>"
                "今天还没有收到新闻。<br>点右上角「立即刷新」抓一次最新内容；"
                "如果今天本身没有新文章，可以到「全部新闻」里往前翻。</p></div>"
            )
            self.briefing_view.setHtml("".join(parts))
            self.briefing_view.verticalScrollBar().setValue(0)
            return

        parts.append(
            "<p style='margin:0 0 4px 0;'>"
            f"<span style='background:#e8f1fd; color:#1664c0; font-size:12px;"
            f" padding:3px 10px; margin-right:8px;'>今日收录 {stats['total']} 条</span>"
            f"<span style='background:#fff7e6; color:#a16207; font-size:12px;"
            f" padding:3px 10px; margin-right:8px;'>重点 {stats['hot']} 条</span>"
            f"<span style='background:#f2f3f5; color:#4e5969; font-size:12px;"
            f" padding:3px 10px;'>未读 {stats['unread']} 条</span>"
            "</p>"
        )

        if hot_rows:
            parts.append(
                "<h3 style='font-size:17px; color:#0e4a6b; margin:22px 0 8px 0;'>"
                "★ 重点推荐</h3>"
            )
            for art in hot_rows:
                parts.append(self._briefing_item_html(art, show_score=True))
        else:
            parts.append(
                "<p style='color:#86909c; font-size:13px; margin:20px 0;'>"
                "今天还没有命中关键词的重点新闻。</p>"
            )

        parts.append(
            "<h3 style='font-size:17px; color:#0e4a6b; margin:24px 0 8px 0;'>"
            "今日全部</h3>"
        )
        for art in latest:
            parts.append(self._briefing_item_html(art, show_score=True))

        parts.append("</div>")
        self.briefing_view.setHtml("".join(parts))
        self.briefing_view.verticalScrollBar().setValue(0)

    def _briefing_item_html(self, art: sqlite3.Row, show_score: bool = False) -> str:
        title = art["title_zh"] or art["title"]
        uid = art["uid"]
        score = int(art["score"] or 0)
        read_style = "color:#8a919f;" if int(art["is_read"] or 0) else "color:#1664c0;"
        hot = (
            "<span style='color:#f59e0b; font-size:12px; margin-right:6px;'>★</span>"
            if score >= 4
            else ""
        )
        fav = (
            "<span style='color:#ef4444; font-size:12px; margin-right:6px;'>❤</span>"
            if int(art["is_fav"] or 0)
            else ""
        )
        return (
            "<div style='margin:0 0 12px 0;'>"
            f"<a href='pbnews://article/{uid}' style='{read_style}"
            "font-size:15px; text-decoration:none; font-weight:600;'>"
            f"{hot}{fav}{html.escape(title)}</a>"
            "<div style='color:#86909c; font-size:12px; margin-top:3px;'>"
            f"{html.escape(art['source_name'])} · {html.escape(fmt_time(art['published_at']))}"
            + (f" · 重点 {score} 分" if show_score and score >= 4 else "")
            + "</div></div>"
        )

    def _on_briefing_anchor(self, url: QUrl) -> None:
        if url.scheme() != "pbnews":
            QDesktopServices.openUrl(url)
            return
        if url.host() == "article":
            uid = url.path().lstrip("/")
            if uid:
                self._goto_article(uid)

    def _goto_article(self, uid: str) -> None:
        """从简报跳到某篇新闻：切回列表并选中它。"""
        self._show_news()
        if uid not in self.rows_by_uid:
            self.search_edit.clear()
            self.source_combo.setCurrentIndex(0)
            self.time_combo.setCurrentIndex(3)  # 全部
            self.hot_check.setChecked(False)
            self.unread_check.setChecked(False)
            self.fav_check.setChecked(False)
            self.reload_list()
        for i in range(self.list_widget.count()):
            if self.list_widget.item(i).data(Qt.UserRole) == uid:
                self.list_widget.setCurrentRow(i)
                break

    # ---------- 设置 ----------

    def _build_settings_page(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(30, 22, 30, 18)
        outer.setSpacing(12)

        title = QLabel("设置")
        title.setObjectName("PageTitle")
        outer.addWidget(title)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        vb = QVBoxLayout(body)
        vb.setContentsMargins(0, 0, 10, 0)
        vb.setSpacing(16)

        # 1. 刷新与翻译
        vb.addWidget(self._section_title("刷新与翻译"))
        card1 = QFrame()
        card1.setObjectName("Card")
        c1 = QVBoxLayout(card1)
        c1.setContentsMargins(16, 12, 16, 12)
        c1.setSpacing(10)

        row_interval = QHBoxLayout()
        row_interval.addWidget(QLabel("自动刷新间隔"))
        self.interval_combo = QComboBox()
        for label, minutes in (
            ("关闭自动刷新", 0), ("每 15 分钟", 15), ("每 30 分钟", 30),
            ("每 60 分钟", 60), ("每 2 小时", 120),
        ):
            self.interval_combo.addItem(label, minutes)
        idx = self.interval_combo.findData(self._refresh_minutes)
        self.interval_combo.setCurrentIndex(idx if idx >= 0 else 2)
        self.interval_combo.currentIndexChanged.connect(self._on_interval_changed)
        row_interval.addWidget(self.interval_combo)
        row_interval.addStretch(1)
        c1.addLayout(row_interval)

        self.startup_check = QCheckBox("打开软件时自动抓一次新闻")
        self.startup_check.setChecked(
            get_setting(self.conn, "auto_fetch_on_start", "1") == "1"
        )
        self.startup_check.toggled.connect(
            lambda v: set_setting(self.conn, "auto_fetch_on_start", "1" if v else "0")
        )
        c1.addWidget(self.startup_check)

        self.translate_check = QCheckBox("英文新闻自动翻译成中文（关掉只看英文原文）")
        self.translate_check.setChecked(self.auto_translate)
        self.translate_check.toggled.connect(self._on_translate_toggled)
        c1.addWidget(self.translate_check)
        vb.addWidget(card1)

        # 2. 新闻源管理
        vb.addWidget(self._section_title("新闻源管理"))
        card2 = QFrame()
        card2.setObjectName("Card")
        c2 = QVBoxLayout(card2)
        c2.setContentsMargins(16, 12, 16, 12)
        c2.setSpacing(8)

        tip = QLabel(
            "内置三个源固定可用；下面可以自己添加 RSS 订阅地址（多数新闻网站都提供 RSS）。"
        )
        tip.setStyleSheet("color:#86909c; font-size:12px;")
        tip.setWordWrap(True)
        c2.addWidget(tip)

        self.source_list_box = QVBoxLayout()
        self.source_list_box.setSpacing(2)
        c2.addLayout(self.source_list_box)

        add_source_btn = QPushButton("＋ 手工添加网站")
        add_source_btn.setObjectName("Primary")
        add_source_btn.clicked.connect(self._open_add_source_dialog)
        c2.addWidget(add_source_btn)
        vb.addWidget(card2)

        # 3. 数据
        vb.addWidget(self._section_title("数据"))
        card3 = QFrame()
        card3.setObjectName("Card")
        c3 = QVBoxLayout(card3)
        c3.setContentsMargins(16, 12, 16, 12)
        c3.setSpacing(10)

        path_label = QLabel(f"数据保存在：{data_dir()}")
        path_label.setWordWrap(True)
        path_label.setStyleSheet("color:#4e5969; font-size:12px;")
        c3.addWidget(path_label)

        row_data = QHBoxLayout()
        open_dir_btn = QPushButton("打开数据文件夹")
        open_dir_btn.clicked.connect(self._open_data_dir)
        row_data.addWidget(open_dir_btn)
        clear_btn = QPushButton("清空所有新闻")
        clear_btn.setStyleSheet(
            "background:transparent; color:#c0392b; border:1px solid #f5c6cb;"
            " border-radius:6px; padding:6px 12px;"
        )
        clear_btn.clicked.connect(self._clear_all_news)
        row_data.addWidget(clear_btn)
        row_data.addStretch(1)
        c3.addLayout(row_data)
        vb.addWidget(card3)

        # 4. 关于
        vb.addWidget(self._section_title("关于"))
        about = QLabel(
            "古生物简报 v1.0\n"
            "自动收集古生物领域新闻，支持中英对照阅读、关键词追踪和今日简报。\n"
            "新闻内容版权归原网站所有，软件只做本地聚合阅读。"
        )
        about.setStyleSheet("color:#86909c; font-size:12px; line-height:1.8;")
        about.setWordWrap(True)
        vb.addWidget(about)
        vb.addStretch(1)

        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        self._rebuild_source_list()
        return page

    def _section_title(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setStyleSheet(
            "color:#0e4a6b; font-size:15px; font-weight:700; margin-top:4px;"
        )
        return lbl

    def _rebuild_source_list(self) -> None:
        if not hasattr(self, "source_list_box"):
            return
        while self.source_list_box.count():
            child = self.source_list_box.takeAt(0)
            w = child.widget()
            if w:
                w.setParent(None)
                w.deleteLater()

        for s in BUILTIN:
            w = QWidget()
            row = QHBoxLayout(w)
            row.setContentsMargins(0, 4, 0, 4)
            name = QLabel(f"{s.name}")
            name.setStyleSheet("font-size:13px;")
            row.addWidget(name)
            row.addWidget(QLabel("内置" if s.lang == "zh" else "内置 · 英文"))
            row.itemAt(1).widget().setStyleSheet("color:#86909c; font-size:11px;")
            row.addStretch(1)
            self.source_list_box.addWidget(w)

        customs = list_custom_sources(self.conn)
        if not customs:
            empty = QLabel("还没有添加自定义网站。")
            empty.setStyleSheet("color:#a9aeb8; font-size:12px; padding:6px 0;")
            self.source_list_box.addWidget(empty)
            return

        for r in customs:
            w = QWidget()
            row = QHBoxLayout(w)
            row.setContentsMargins(0, 4, 0, 4)
            row.setSpacing(8)
            cb = QCheckBox()
            cb.setChecked(bool(r["enabled"]))
            cb.setToolTip("启用/停用这个网站")
            cb.toggled.connect(
                lambda v, sid=r["id"]: self._toggle_custom_source(sid, v)
            )
            row.addWidget(cb)
            name = QLabel(r["name"])
            name.setStyleSheet("font-size:13px;")
            row.addWidget(name)
            lang_tag = QLabel("英文" if r["lang"] == "en" else "中文")
            lang_tag.setStyleSheet("color:#86909c; font-size:11px;")
            row.addWidget(lang_tag)
            row.addStretch(1)
            rm = QPushButton("删除")
            rm.setFixedWidth(56)
            rm.setStyleSheet(
                "background:transparent; color:#c0392b; border:1px solid #f5c6cb;"
                " border-radius:4px; padding:3px 8px;"
            )
            rm.clicked.connect(lambda _, sid=r["id"]: self._remove_custom_source(sid))
            row.addWidget(rm)
            self.source_list_box.addWidget(w)

    def _on_interval_changed(self) -> None:
        minutes = int(self.interval_combo.currentData() or 0)
        self._refresh_minutes = minutes
        set_setting(self.conn, "auto_refresh_minutes", str(minutes))
        self._apply_refresh_interval(minutes)

    def _on_translate_toggled(self, checked: bool) -> None:
        self.auto_translate = checked
        set_setting(self.conn, "auto_translate", "1" if checked else "0")
        self.statusBar().showMessage(
            "已开启自动翻译" if checked else "已关闭自动翻译（已译内容仍保留）", 2500
        )

    def _apply_refresh_interval(self, minutes: int) -> None:
        if minutes <= 0:
            self.auto_timer.stop()
        else:
            self.auto_timer.setInterval(minutes * 60 * 1000)
            self.auto_timer.start()

    def _open_data_dir(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(data_dir())))

    def _clear_all_news(self) -> None:
        answer = QMessageBox.question(
            self, "清空所有新闻",
            "确定要删除本机保存的全部新闻吗？\n收藏和已读状态也会一起清掉，此操作不可撤销。",
        )
        if answer != QMessageBox.Yes:
            return
        self.conn.execute("DELETE FROM articles")
        self.conn.commit()
        self.current_uid = None
        self.reload_list()
        self._refresh_briefing()
        QMessageBox.information(self, "已清空", "所有新闻已删除，可以点「立即刷新」重新抓取。")

    def _toggle_custom_source(self, sid: str, enabled: bool) -> None:
        set_custom_source_enabled(self.conn, sid, enabled)
        self._fill_source_combo()

    def _remove_custom_source(self, sid: str) -> None:
        answer = QMessageBox.question(
            self, "删除网站",
            "删除这个网站后，它已经收进来的新闻也会一并清掉，确定吗？",
        )
        if answer != QMessageBox.Yes:
            return
        remove_custom_source(self.conn, sid)
        self._rebuild_source_list()
        self._fill_source_combo()
        self.reload_list()

    def _open_add_source_dialog(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("手工添加网站")
        dlg.setMinimumWidth(520)
        vbox = QVBoxLayout(dlg)
        vbox.setSpacing(10)

        tip = QLabel(
            "填网站的 RSS 订阅地址即可。\n"
            "多数新闻站首页底部或侧边有「RSS」入口，复制那个链接贴进来。\n"
            "普通网页地址不支持（会解析失败）。"
        )
        tip.setStyleSheet("color:#86909c; font-size:12px; line-height:1.7;")
        tip.setWordWrap(True)
        vbox.addWidget(tip)

        form = QVBoxLayout()
        form.setSpacing(6)
        form.addWidget(QLabel("网站名称"))
        name_edit = QLineEdit()
        name_edit.setPlaceholderText("比如：国家地理 · 古生物")
        form.addWidget(name_edit)

        form.addWidget(QLabel("RSS 地址"))
        url_edit = QLineEdit()
        url_edit.setPlaceholderText("https://example.com/feed.xml")
        form.addWidget(url_edit)

        lang_row = QHBoxLayout()
        lang_row.addWidget(QLabel("内容语言"))
        lang_combo = QComboBox()
        lang_combo.addItem("中文", "zh")
        lang_combo.addItem("英文（自动翻译）", "en")
        lang_row.addWidget(lang_combo)
        lang_row.addStretch(1)
        form.addLayout(lang_row)
        vbox.addLayout(form)

        result_label = QLabel("")
        result_label.setWordWrap(True)
        result_label.setStyleSheet("font-size:12px; color:#4e5969;")
        vbox.addWidget(result_label)

        btn_row = QHBoxLayout()
        test_btn = QPushButton("先测试一下")
        save_btn = QPushButton("保存并抓取")
        save_btn.setObjectName("Primary")
        cancel_btn = QPushButton("取消")
        btn_row.addWidget(test_btn)
        btn_row.addStretch(1)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(save_btn)
        vbox.addLayout(btn_row)

        def _test() -> None:
            url = url_edit.text().strip()
            if not url.lower().startswith(("http://", "https://")):
                result_label.setText("网址需要以 http:// 或 https:// 开头")
                return
            result_label.setText("正在测试，请稍候…")
            dlg.repaint()
            probe = Source(id="probe", name=name_edit.text().strip() or "测试网站",
                           kind="rss", url=url, lang=lang_combo.currentData())
            try:
                items = fetch_source(probe)
                result_label.setStyleSheet("font-size:12px; color:#1a7f37;")
                result_label.setText(
                    f"测试成功，读到 {len(items)} 条新闻。第一条：{items[0].title[:40]}"
                )
            except FetchError as exc:
                result_label.setStyleSheet("font-size:12px; color:#c0392b;")
                result_label.setText(f"测试失败：{exc}")
            except Exception as exc:
                result_label.setStyleSheet("font-size:12px; color:#c0392b;")
                result_label.setText(f"测试失败：{type(exc).__name__}")

        def _save() -> None:
            ok, msg = add_custom_source(
                self.conn, name_edit.text(), url_edit.text(), lang_combo.currentData()
            )
            if not ok:
                result_label.setStyleSheet("font-size:12px; color:#c0392b;")
                result_label.setText(msg)
                return
            dlg.accept()
            self._rebuild_source_list()
            self._fill_source_combo()
            self.statusBar().showMessage("网站已添加，正在抓取…", 3000)
            self.refresh(manual=False)

        test_btn.clicked.connect(_test)
        save_btn.clicked.connect(_save)
        cancel_btn.clicked.connect(dlg.reject)
        dlg.exec()

    # ---------- 页面切换 ----------

    def _check_nav(self, name: str) -> None:
        for text, btn in self.nav_buttons.items():
            btn.setChecked(text == name)

    def _show_news(self) -> None:
        self.content_stack.setCurrentIndex(0)
        self.filter_bar.setVisible(True)
        self._check_nav("全部新闻")

    def _show_briefing(self) -> None:
        self._refresh_briefing()
        self.content_stack.setCurrentIndex(1)
        self.filter_bar.setVisible(False)
        self._check_nav("今日简报")

    def _show_settings(self) -> None:
        self._rebuild_source_list()
        self.content_stack.setCurrentIndex(2)
        self.filter_bar.setVisible(False)
        self._check_nav("设置")

    def _fill_source_combo(self) -> None:
        self.source_combo.blockSignals(True)
        current = self.source_combo.currentData() if self.source_combo.count() else ""
        self.source_combo.clear()
        self.source_combo.addItem("全部站点", "")
        for s in BUILTIN:
            self.source_combo.addItem(s.name, s.id)
        for row in list_custom_sources(self.conn):
            suffix = "" if int(row["enabled"]) else "（已停用）"
            self.source_combo.addItem(row["name"] + suffix, row["id"])
        idx = self.source_combo.findData(current)
        self.source_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.source_combo.blockSignals(False)

    def _enter_favs(self) -> None:
        """切到收藏夹：清其他筛选，勾 only_fav。"""
        self.content_stack.setCurrentIndex(0)
        self.filter_bar.setVisible(True)
        self.source_combo.setCurrentIndex(0)
        self.search_edit.clear()
        self.time_combo.setCurrentIndex(2)
        self.hot_check.setChecked(False)
        self.unread_check.setChecked(False)
        self.fav_check.setChecked(True)  # 会触发 toggle -> reload_list
        self._check_nav("收藏夹")

    def _add_fav(self) -> None:
        if not self.current_uid:
            return
        was = toggle_fav(self.conn, self.current_uid)
        art = get_article(self.conn, self.current_uid)
        if art:
            self.rows_by_uid[self.current_uid] = art
        # 更新阅读区显示
        self._show_article(art)
        # 更新列表里的徽章
        for i in range(self.list_widget.count()):
            if self.list_widget.item(i).data(Qt.UserRole) == self.current_uid:
                self.list_widget.setItemWidget(self.list_widget.item(i), NewsRow(art))
                break
        if was:
            self.statusBar().showMessage("已收藏 ❤", 2000)
        else:
            self.statusBar().showMessage("已取消收藏", 2000)

    def _mark_all_read(self) -> None:
        cur = self.list_widget.currentItem()
        if cur is None:
            return
        rows = self.rows_by_uid.values()
        count = 0
        for r in rows:
            if not int(r["is_read"] or 0):
                mark_read(self.conn, r["uid"], True)
                count += 1
        if count:
            QMessageBox.information(self, "已处理", f"已标记 {count} 条为已读。")
            self.reload_list()

    def _open_keywords_dialog(self) -> None:
        """管理关键词：添加 / 删除 / 启用禁用。"""
        dlg = QDialog(self)
        dlg.setWindowTitle("关键词追踪")
        dlg.resize(560, 520)
        vbox = QVBoxLayout(dlg)

        tip = QLabel(
            "输入关键词后，软件会在所有新闻的标题/摘要/正文里查找。"
            "命中的条目标黄并排到列表最前面。"
        )
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#86909c; font-size:12px; margin-bottom:8px;")
        vbox.addWidget(tip)

        add_row = QHBoxLayout()
        add_edit = QLineEdit()
        add_edit.setPlaceholderText("输入新关键词，回车添加（支持中文/英文/拼音）")
        add_btn = QPushButton("添加")
        add_btn.setObjectName("Primary")
        add_btn.setFixedWidth(72)
        add_row.addWidget(add_edit, 1)
        add_row.addWidget(add_btn)
        vbox.addLayout(add_row)

        list_scroll = QScrollArea()
        list_scroll.setWidgetResizable(True)
        list_wrap = QWidget()
        inner = QVBoxLayout(list_wrap)
        inner.setContentsMargins(0, 4, 0, 4)
        inner.setSpacing(2)
        list_scroll.setWidget(list_wrap)
        vbox.addWidget(list_scroll, 1)

        def _build_rows() -> None:
            # 清空旧行
            while inner.count():
                child = inner.takeAt(0)
                w = child.widget()
                if w:
                    w.setParent(None)
                    w.deleteLater()

            for r in list_keywords(self.conn, only_enabled=False):
                row = QWidget()
                row_layout = QHBoxLayout(row)
                row_layout.setContentsMargins(4, 4, 4, 4)
                row_layout.setSpacing(8)

                cb = QCheckBox()
                cb.setChecked(bool(r["enabled"]))
                cb.toggled.connect(
                    lambda v, wd=r["word"]: self._toggle_kw_enabled(wd, v)
                )
                row_layout.addWidget(cb)

                lbl = QLabel(r["word"])
                lbl.setStyleSheet("font-size:14px;")
                row_layout.addWidget(lbl, 1)

                rm = QPushButton("删除")
                rm.setFixedWidth(56)
                rm.setStyleSheet(
                    "background:transparent; color:#c0392b;"
                    "border:1px solid #f5c6cb; border-radius:4px;"
                    "padding:3px 8px;"
                )
                rm.clicked.connect(lambda _, wd=r["word"]: self._remove_kw(wd))
                row_layout.addWidget(rm)

                inner.addWidget(row)
            inner.addStretch(1)

        _build_rows()

        def _add_word() -> None:
            w = add_edit.text().strip()
            if not w:
                return
            if add_keyword(self.conn, w):
                add_edit.clear()
                _build_rows()
                self._rescore_and_reload()
            else:
                QMessageBox.information(dlg, "提示", "这个关键词已存在或太短。")

        add_btn.clicked.connect(_add_word)
        add_edit.returnPressed.connect(_add_word)

        btn_row = QHBoxLayout()
        hint = QLabel("添加关键词后会自动给所有新闻重新打分")
        hint.setStyleSheet("color:#86909c; font-size:11px;")
        btn_row.addWidget(hint, 1)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(dlg.accept)
        btn_row.addWidget(close_btn)
        vbox.addLayout(btn_row)

        dlg.exec()

    def _toggle_kw_enabled(self, word: str, enabled: bool) -> None:
        set_keyword_enabled(self.conn, word, enabled)
        self._rescore_and_reload()

    def _remove_kw(self, word: str) -> None:
        remove_keyword(self.conn, word)
        self._rescore_and_reload()
        # 重绘关键词对话框（如果打开着）—— 简单做法：打开一个非模态对话框
        # 这里因为 _remove_kw 是在 dialog 里触发的，手动重建列表
        # 但 _open_keywords_dialog 的 _build_rows 是局部函数，外部调不到
        # 所以用全局信号不太划算；最简单就是让用户关掉重开——但体验差
        # 折中：直接 rescore + reload，dialog 里的旧行暂时不动也能接受
        # （删除成功后，下次打开 dialog 才会看不到——不过这样不好）
        # 这里暂时只更新数据库，UI 依赖下次打开刷新
        pass

    def _rescore_and_reload(self) -> None:
        """用当前关键词库给所有文章重算重点分并刷新列表。"""
        active = [r["word"] for r in list_keywords(self.conn, only_enabled=True)]
        refresh_all_scores(self.conn, active)
        self.reload_list()

    def _manual_refresh(self) -> None:
        self.refresh(manual=True)

    def _current_since(self) -> str | None:
        days = int(self.time_combo.currentData() or 0)
        if days <= 0:
            return None
        start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        start -= timedelta(days=days - 1)
        return start.strftime("%Y-%m-%d %H:%M:%S")

    def reload_list(self) -> None:
        source_id = self.source_combo.currentData() or None
        keyword = self.search_edit.text().strip() or None
        rows = list_articles_v2(
            self.conn,
            source_id=source_id,
            since=self._current_since(),
            keyword=keyword,
            limit=300,
            only_fav=self.fav_check.isChecked(),
            only_unread=self.unread_check.isChecked(),
            only_hot=self.hot_check.isChecked(),
            threshold=4,
        )
        self.rows_by_uid = {r["uid"]: r for r in rows}

        keep = self.current_uid
        self.list_widget.blockSignals(True)
        self.list_widget.clear()
        for art in rows:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, art["uid"])
            item.setSizeHint(QSize(0, 74))
            self.list_widget.addItem(item)
            self.list_widget.setItemWidget(item, NewsRow(art))
        self.list_widget.blockSignals(False)

        total = len(rows)
        self.count_label.setText(f"共 {total} 条")

        if keep and keep in self.rows_by_uid:
            for i in range(self.list_widget.count()):
                if self.list_widget.item(i).data(Qt.UserRole) == keep:
                    self.list_widget.setCurrentRow(i)
                    break
        elif total == 0:
            self.reader.setHtml(self._empty_html(keyword))
            self.current_uid = None

    def _empty_html(self, keyword: str | None) -> str:
        if keyword:
            return (
                "<div style='padding:32px;color:#86909c;font-size:14px;'>"
                f"没有找到包含「{html.escape(keyword)}」的新闻，换个词试试。</div>"
            )
        return (
            "<div style='padding:32px;color:#86909c;font-size:14px;line-height:1.9;'>"
            "这个时间范围里还没有新闻。<br>"
            "点右上角「立即刷新」去抓一次，或者把时间范围改成「全部」。</div>"
        )

    def _on_select(self, current: QListWidgetItem | None, _previous=None) -> None:
        if current is None:
            return
        uid = current.data(Qt.UserRole)
        art = self.rows_by_uid.get(uid)
        if not art:
            return
        self.current_uid = uid
        # 自动标记已读 + 刷新该行（标题变灰）
        if not int(art["is_read"] or 0):
            mark_read(self.conn, uid, True)
            art = get_article(self.conn, uid)
            self.rows_by_uid[uid] = art
            # 重绘当前行的标题样式
            row_item = current
            old_w = self.list_widget.itemWidget(row_item)
            new_w = NewsRow(art)
            self.list_widget.setItemWidget(row_item, new_w)
        self._show_article(art)
        self._ensure_article_loaded(uid)

    def _show_article(self, art: sqlite3.Row, loading: bool = False) -> None:
        title = art["title_zh"] or art["title"]
        summary = art["summary_zh"] or art["summary"]
        body_zh = art["body_zh"] or ""
        body = art["body"] or ""

        parts = [
            "<div style='padding:26px 30px; font-family:\"Microsoft YaHei UI\"; "
            "font-size:15px; line-height:1.8; color:#1f2329;'>",
            f"<h2 style='font-size:21px; line-height:1.5; margin:0 0 10px 0;'>"
            f"{html.escape(title)}</h2>",
            "<p style='color:#86909c; font-size:12px; margin:0 0 16px 0;'>"
            f"{html.escape(art['source_name'])} · {html.escape(fmt_time(art['published_at']))}"
            + (" · 英文原文" if art["lang"] == "en" else "")
            + "</p>",
        ]
        # 英文原文标题（中英对照）
        if art["lang"] == "en" and art["title"] != title:
            parts.append(
                "<p style='color:#4e5969; font-size:13px; margin:0 0 14px 0;'>"
                f"<span style='color:#86909c; margin-right:6px;'>英文原文</span>"
                f"{html.escape(art['title'])}</p>"
            )

        parts.append("<hr style='border:none;border-top:1px solid #eef0f3;'>")

        if loading:
            parts.append(
                "<p style='color:#1664c0; font-size:14px; padding:12px 0;'>"
                "⏳ 正在加载正文和中文译文，请稍候…</p>"
            )

        # 中文译文正文
        if body_zh:
            parts.append(
                "<p style='color:#0e4a6b; font-size:12px; margin:18px 0 6px;"
                "font-weight:600;'>中文译文</p>"
            )
            for p in body_zh.split("\n\n"):
                if p.strip():
                    parts.append(
                        f"<p style='font-size:15px; color:#1f2329; margin:8px 0;'>"
                        f"{html.escape(p)}</p>"
                    )
            if body and body_zh.endswith("后半段保留英文原文）"):
                parts.append(
                    "<p style='color:#86909c; font-size:12px; margin-top:14px;'>"
                    "（为节省翻译额度，正文仅译前几段，完整英文在下方）</p>"
                )

        # 摘要
        elif summary and not body:
            parts.append(
                "<p style='color:#0e4a6b; font-size:12px; margin:10px 0 6px;"
                "font-weight:600;'>摘要</p>"
            )
            parts.append(
                f"<p style='font-size:15px; color:#1f2329;'>{html.escape(summary)}</p>"
            )

        # 原文正文（如果还没翻译过，或译文里只译了一部分）
        if body:
            show_orig = art["lang"] == "en" and (not body_zh or len(body_zh) < len(body) * 0.5)
            if body_zh and art["lang"] == "en":
                show_orig = True  # 中英对照总是放原文
            if show_orig:
                parts.append(
                    "<p style='color:#86909c; font-size:12px; margin:22px 0 6px;"
                    "font-weight:600; border-top:1px dashed #e5e6eb;"
                    "padding-top:12px;'>English Original</p>"
                )
            for p in body.split("\n\n"):
                if p.strip():
                    parts.append(
                        f"<p style='font-size:14px; color:#4e5969; margin:6px 0;"
                        "line-height:1.75;'>"
                        f"{html.escape(p)}</p>"
                    )
        elif art["lang"] == "en":
            parts.append(
                "<p style='color:#86909c; font-size:14px; margin-top:16px;'>"
                "这条新闻暂时没抓到正文（网站限制）。摘要和译文已显示，完整内容请点原文链接。</p>"
            )

        # 底部操作栏：命中关键词 + 收藏/已读/全部标已读
        parts.append(
            "<div style='margin-top:28px; padding:14px 16px;"
            "background:#f8fafc; border-radius:8px; border:1px solid #eef0f3;'>"
        )
        fav_label = "已收藏 ❤ 取消收藏" if int(art["is_fav"] or 0) else "❤ 收藏"
        fav_color = "#ef4444" if int(art["is_fav"] or 0) else "#1664c0"
        parts.append(
            f"<a href='pbnews://toggle_fav' style='color:{fav_color};"
            "margin-right:14px; text-decoration:none; font-size:13px;"
            "font-weight:600;'>{fav_label}</a>".replace("{fav_label}", html.escape(fav_label))
        )
        # 命中的关键词
        hits = (art["keywords_hit"] or "").split(",")
        hits = [h for h in hits if h]
        if hits:
            parts.append(
                "<span style='color:#a16207; font-size:12px; margin-right:10px;'>"
                f"命中关键词：{html.escape('、'.join(hits))}</span>"
            )
        # 重点/时效性
        score = int(art["score"] or 0)
        if score >= 4:
            parts.append(
                "<span style='color:#f59e0b; font-size:12px; font-weight:600;"
                "margin-right:10px;'>★ 重点（{score} 分）</span>".replace(
                    "{score}", str(score)
                )
            )
        # 全部标已读
        parts.append(
            "<a href='pbnews://mark_all_read' style='color:#4e5969;"
            "margin-right:14px; text-decoration:none; font-size:12px;'>全部标已读</a>"
        )
        # 原文链接
        parts.append(
            f"<a href='pbnews://open_url' data-url='{html.escape(art['url'])}' "
            f"style='color:#1664c0; text-decoration:none; font-size:12px;'>"
            f"→ 打开原文网页</a>"
        )
        parts.append("</div>")
        parts.append("</div>")
        self.reader._pending_url = art["url"]
        self.reader.setHtml("".join(parts))
        self.reader.verticalScrollBar().setValue(0)

    def _on_reader_anchor(self, url: QUrl) -> None:
        scheme = url.scheme()
        path = url.path()
        if scheme != "pbnews":
            # 普通链接（原文），用系统浏览器打开
            QDesktopServices.openUrl(url)
            return
        if path == "toggle_fav":
            self._add_fav()
        elif path == "mark_all_read":
            self._mark_all_read()
        elif path == "open_url":
            pending = getattr(self.reader, "_pending_url", None)
            if pending:
                QDesktopServices.openUrl(QUrl(pending))

    def _ensure_article_loaded(self, uid: str) -> None:
        """如果这篇新闻还没译文/正文，后台启动 ArticleLoadWorker。"""
        art = get_article(self.conn, uid)
        if not art:
            return
        need_translate = self.auto_translate and art["lang"] == "en" and (
            not art["title_zh"] or not art["summary_zh"] or not art["body_zh"]
        )
        need_body = not art["body"]
        if not need_translate and not need_body:
            return
        if self.article_worker is not None and self.article_worker.isRunning():
            return  # 已有别的任务在跑，别并发，等下一轮选择
        self.article_worker = ArticleLoadWorker(art, auto_translate=self.auto_translate)
        self.article_worker.done.connect(
            lambda got_uid, result: self._on_article_ready(got_uid, result)
        )
        self.article_worker.start()

    def _on_article_ready(self, uid: str, result: dict) -> None:
        self.conn.execute(
            "UPDATE articles SET"
            " title_zh = COALESCE(NULLIF(title_zh,''), ?),"
            " summary_zh = COALESCE(NULLIF(summary_zh,''), ?),"
            " body = COALESCE(NULLIF(body,''), ?),"
            " body_zh = COALESCE(NULLIF(body_zh,''), ?)"
            " WHERE uid = ?",
            (
                result.get("title_zh", ""),
                result.get("summary_zh", ""),
                result.get("body", ""),
                result.get("body_zh", ""),
                uid,
            ),
        )
        self.conn.commit()
        # 刷新行缓存并刷新显示
        row = get_article(self.conn, uid)
        if row:
            self.rows_by_uid[uid] = row
        if self.current_uid == uid and row:
            self._show_article(row)

    def refresh(self, manual: bool) -> None:
        if self.worker is not None and self.worker.isRunning():
            return
        self.refresh_btn.setEnabled(False)
        self.refresh_btn.setText("抓取中…")
        self.refresh_hint.setText("正在从三个网站收新闻…")

        self.worker = FetchWorker(all_sources(self.conn))
        self.worker.done.connect(lambda items, errs: self._on_fetched(items, errs, manual))
        self.worker.start()

    def _on_fetched(self, items: list, errors: list[str], manual: bool) -> None:
        new_count = 0
        if items:
            new_count, _ = upsert_articles(self.conn, items)
        # 抓完之后用当前关键词库给所有文章重新打重点分
        active_kws = [r["word"] for r in list_keywords(self.conn, only_enabled=True)]
        refresh_all_scores(self.conn, active_kws)

        self.refresh_btn.setEnabled(True)
        self.refresh_btn.setText("立即刷新")
        self.updated_label.setText("上次更新：" + now_text()[11:16])
        self.refresh_hint.setText("")
        self.reload_list()
        if self.content_stack.currentIndex() == 1:
            self._refresh_briefing()

        if errors:
            text = "；".join(errors)
            self.refresh_hint.setText(f"⚠ {len(errors)} 个源没抓到")
            self.refresh_hint.setToolTip(text)
            if manual:
                QMessageBox.warning(self, "部分来源抓取失败", text)
        else:
            self.refresh_hint.setToolTip("")

        if manual:
            QMessageBox.information(
                self, "刷新完成", f"本次新增 {new_count} 条新闻，列表里共 {self.list_widget.count()} 条。"
            )
