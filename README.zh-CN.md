# fresh-web

**为 Claude Code 提供实时、带引用的网络访问。无需 API 密钥，无需账号，无遥测，无需 `pip install`。**

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**网站:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/zh-CN/index.html) — Vobank 全部 Claude Code 插件一览

fresh-web 是一个 Claude Code 插件，同时也是一个基于 stdio 的 [MCP](https://modelcontextprotocol.io) 服务器，完全使用 Python 标准库（3.9+）编写。它为模型提供五个工具，用于搜索实时网络、读取网页，并返回带编号引用和日期的原文片段。

## 安装

### 作为 Claude Code 插件（推荐）

```text
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install fresh-web@vobank
```

要求：`PATH` 中有 Python 3.9+（`python3` 或 `python`；在 Windows 上也可使用 `py` 启动器）。

### 从克隆的仓库作为普通 MCP 服务器

```bash
git clone https://github.com/Vobank/fresh-web
claude mcp add fresh-web -- /path/to/fresh-web/launcher/fresh-web
```

在 Windows 上请使用 `C:\path\to\fresh-web\launcher\fresh-web.cmd`。可通过 `-e` 传入设置，例如 `claude mcp add fresh-web -e FRESH_WEB_REGION=de-DE -- /path/to/fresh-web/launcher/fresh-web`。

### 其他 MCP 客户端

任何能启动 stdio 服务器的客户端都可以使用。通用配置：

```json
{
  "mcpServers": {
    "fresh-web": {
      "command": "/path/to/fresh-web/launcher/fresh-web",
      "env": { "FRESH_WEB_REGION": "auto" }
    }
  }
}
```

检查一切是否正常（搜索后端是通过抓取实现的，可能失效）：

```bash
cd /path/to/fresh-web
PYTHONPATH=. python -m fresh_web doctor
```

## 工具

| 工具 | 作用 |
|---|---|
| `web_search` | 搜索实时网络（`kind`：`web`、`news`、`tech`；`freshness`：`day`、`week`、`month`、`year`）。已知时结果带有 ISO 日期。 |
| `web_read` | 获取 URL，并返回 HTML、RSS/Atom、JSON、纯文本或简单 PDF 的干净 Markdown，附发布/修改日期。长页面通过 `start` 分页。 |
| `web_research` | 一次调用：搜索、并行读取排名靠前的来源，返回最相关的**原文**片段，附 `[n]` 引用和日期。偏离主题的来源会被跳过，由下一条结果替补。不做 AI 摘要：由 Claude 撰写答案。 |
| `web_verify` | 核查单个事实性论断：搜索支持与反驳的来源，阅读后返回带日期的片段。 |
| `package_intel` | 检查项目的依赖（Python、npm、Rust、Go 的锁文件）：来自 OSV.dev 的已知漏洞及带日期的安全公告链接、最新版本、deprecated / yanked 标记。只发送包名和版本号。参见 [README.md](docs/guide.md#dependency-check)（英文）。 |

命令行中同样提供 `search`、`read`、`research`，另有 `doctor`、`clear-cache` 和 `--version`。

## 安全：不可信内容

网页或搜索引擎所控制的一切内容（正文、标题、作者、站点名称、重定向目标、结果标题）都是不可信的：

- 它们被包裹在 `<untrusted-web-content>` 信封中；
- 不可见字符会被移除，URL 以百分号编码形式输出；
- 看起来像提示词注入的行会被标记；
- 私有网络地址被阻止，遵守 `robots.txt`（RFC 9309），每次获取都有硬性超时。

## 配置

全部可选，从环境变量读取。超出范围的数值会被限制到所示范围内。

| 变量 | 默认值 | 含义 |
|---|---|---|
| `FRESH_WEB_TIMEOUT` | `15` | 单次获取的硬性超时（2-120 秒，含重定向）。 |
| `FRESH_WEB_MAX_BYTES` | `5000000` | 每次获取读取（及解压）的响应体上限。 |
| `FRESH_WEB_MAX_REDIRECTS` | `5` | 跟随的重定向次数（0-20），每一跳都会重新校验。 |
| `FRESH_WEB_ALLOW_PRIVATE` | `0` | 允许 localhost / 私有 / 链路本地地址。默认关闭。 |
| `FRESH_WEB_ROBOTS` | `respect` | `respect` 或 `ignore`：读取页面时是否遵守 `robots.txt`。 |
| `FRESH_WEB_RENDER` | `auto` | `auto`：内容只靠 JavaScript 生成的页面（空的应用外壳）由本机 Chrome／Edge 以无头模式渲染，其全部流量都经过地址过滤；`off` 关闭。浏览器路径：`FRESH_WEB_BROWSER`。 |
| `FRESH_WEB_CACHE` | `1` | 启用磁盘缓存。 |
| `FRESH_WEB_CACHE_DIR` | 每用户缓存目录 | 缓存路径。 |
| `FRESH_WEB_CACHE_MAX_MB` | `200` | 缓存大小上限（1-100000，旧条目会被清理）。 |
| `FRESH_WEB_READ_TTL` | `3600` | 已读页面的缓存时长（秒，0-2592000；0 表示禁用）。 |
| `FRESH_WEB_SEARCH_TTL` | `900` | 搜索结果的缓存时长（秒，0-604800；`freshness=day` 上限为 300）。 |
| `FRESH_WEB_HOST_INTERVAL` | `1.0` | 对同一主机发起请求的最小间隔（0-30 秒）。 |
| `FRESH_WEB_USER_AGENT` | `fresh-web/<version> (+https://github.com/Vobank/fresh-web)` | 请求所发送的 User-Agent。 |
| `FRESH_WEB_REGION` | `auto`（未设置） | 搜索区域和 `Accept-Language`（如 `de-DE`）。未设置或为 `auto` 时，查询语言明确则使用该语言的区域，否则使用 `en-US`；设置的值用于所有查询。 |
| `FRESH_WEB_WIKI_LANG` | 区域中的语言部分 | Wikipedia 语言版本（如 `de`）。 |
| `FRESH_WEB_BACKENDS` | 空（全部） | 后端名称白名单（逗号分隔）。 |
| `FRESH_WEB_DISABLE_BACKENDS` | 空 | 后端名称黑名单（如 `google-news`）。 |
| `BRAVE_API_KEY` | 空 | 添加 Brave Search 作为额外后端。 |
| `TAVILY_API_KEY` | 空 | 添加 Tavily 作为额外后端。 |
| `FRESH_WEB_SEARXNG_URL`（或 `SEARXNG_URL`） | 空 | 添加你自己的 SearXNG 实例（可位于私有地址）。 |
| `FRESH_WEB_FLAG_INJECTION` | `1` | 标记输出中类似指令的行。 |
| `FRESH_WEB_LOG_LEVEL` | `WARNING` | Python 日志级别，日志输出到 stderr。 |

## 隐私

fresh-web 没有遥测，也没有账号。它只在你调用工具时发出请求：查询文本会发送到所用的搜索引擎，读取页面时会请求页面本身及对应来源的 `/robots.txt`。本地缓存可通过 `python -m fresh_web clear-cache` 删除。

---

完整文档：[README.md](README.md)（英文）。
