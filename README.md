# 古生物简报

一个面向古生物爱好者的桌面新闻阅读器。自动从三个网站收集古生物相关新闻，支持中英对照阅读、关键词追踪、重点推荐和自定义新闻源。

![图标](assets/icon_preview.png)

## 功能

- **三源自动采集**：中科院古脊椎动物与古人类研究所（IVPP）、ScienceDaily、Phys.org
- **中英对照**：英文新闻自动翻译标题、摘要和正文前几段，原文保留可切换阅读
- **今日简报**：按日期汇总当天新闻，重点新闻置顶推荐，点击直接跳转
- **关键词追踪**：内置 44 个古生物领域关键词，可自行增删；命中的文章自动打标签
- **重点分**：标题命中关键词 +3、正文命中 +1、IVPP 来源 +2、24 小时内 +1，≥4 分标记为重点
- **收藏与已读**：收藏、标记已读，支持「只看重点 / 只看未读 / 只看收藏」筛选
- **自定义新闻源**：手工添加任意 RSS 订阅地址，支持先测试再保存、启用停用、删除
- **设置**：自动刷新间隔、启动自动抓取、翻译开关、数据目录、清空数据
- **本地存储**：数据保存在本机 `%APPDATA%\古生物简报`，不上传任何服务器

## 环境要求

- Windows 10/11
- Python 3.12+
- 依赖见 `requirements.txt`

```bash
pip install -r requirements.txt
```

## 运行

```bash
python main.py
```

也可以双击 `启动古生物简报.bat`（优先启动打包好的 EXE，没有则回退到 Python）。

## 测试

```bash
python -m pytest testing -q
```

共 39 项测试，覆盖 RSS 解析、正文提取、翻译缓存、重点分、关键词、自定义源与设置。

## 打包 EXE

```bash
python -m PyInstaller --noconfirm --clean --onefile --noconsole --name "古生物简报" ^
  --icon "assets\icon.ico" ^
  --hidden-import lxml._elementpath --hidden-import lxml.etree --hidden-import lxml.html ^
  --exclude-module PySide6.QtWebEngineCore --exclude-module PySide6.QtWebEngineWidgets ^
  --exclude-module PySide6.QtQuick --exclude-module PySide6.QtQml ^
  --exclude-module PySide6.Qt3DCore --exclude-module PySide6.Qt3DRender ^
  --exclude-module PySide6.QtMultimedia --exclude-module PySide6.QtCharts ^
  --exclude-module PySide6.QtDataVisualization --exclude-module PySide6.QtPdf ^
  --exclude-module PySide6.QtDesigner --exclude-module PySide6.QtBluetooth ^
  --exclude-module PySide6.QtNfc --exclude-module PySide6.QtLocation ^
  --exclude-module PySide6.QtOpenGL --exclude-module PySide6.QtOpenGLWidgets ^
  main.py
```

产物在 `dist\古生物简报.exe`，约 56 MB。

## 数据存放

| 文件 | 位置 | 说明 |
|---|---|---|
| `news.db` | `%APPDATA%\古生物简报\` | 新闻、收藏、已读、关键词、自定义源、设置 |
| `translate_cache.db` | `%APPDATA%\古生物简报\` | 翻译缓存，失败不缓存、下次自动重试 |

设置环境变量 `PB_DATA_DIR` 可把数据放到其他目录（便携模式）。

## 目录结构

```
古生物简报/
├─ main.py                    # 启动入口
├─ pbnews/
│  ├─ db.py                   # SQLite 建表与增删改查
│  ├─ fetcher.py              # 三个源 + 自定义 RSS 的采集与解析
│  ├─ sources.py              # 内置源定义、自定义源转换
│  ├─ extract.py              # 正文提取
│  ├─ translate.py            # MyMemory 翻译（带节流与缓存）
│  ├─ keywords.py             # 关键词库与默认词
│  ├─ scoring.py              # 重点分计算
│  ├─ paths.py                # 数据目录
│  └─ ui/main_window.py       # 主窗口界面
├─ testing/                   # pytest 测试
├─ assets/                    # 图标等静态资源
└─ 古生物简报-开发日志.md
```

## 说明

- 新闻内容版权归原网站所有，本软件只做本地聚合阅读，不重新分发内容。
- 翻译使用 MyMemory 免费接口，有频率限制，因此只翻译正文前 4 段；失败会自动重试。
- Phys.org 正文页返回 403，故该源只使用 RSS 摘要，不做正文抓取。
- 软件未购买代码签名证书，Windows 首次运行可能提示「已保护你的电脑」，点「更多信息 → 仍要运行」即可。
