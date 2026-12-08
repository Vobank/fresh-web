# fresh-web

**为 Claude Code 提供实时、带引用的网络访问。无需 API 密钥，无需账号，无遥测，无需 `pip install`。**

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**网站:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/zh-CN/index.html) — Vobank 全部 Claude Code 插件一览

<p align="center"><img src="docs/screenshots/read-docs-page.png" alt="fresh-web reading the Python 3.14 What's New page: a dated header, then clean Markdown marked as untrusted web content" width="720"></p>

## 功能

- 搜索实时网络（`web_search`），支持新闻、技术和时效性过滤；结果带有 ISO 日期。
- 将任意 URL 读取为干净的 Markdown（`web_read`）：HTML、RSS/Atom、JSON、文本、简单 PDF。
- 一次调用完成调研（`web_research`）：带 `[n]` 引用的原文段落，不含 AI 摘要。
- 核查一个论断（`web_verify`）以及你的依赖项（`package_intel`，OSV.dev）。
- 无需密钥，无遥测，纯 Python 标准库；网页内容一律视为不可信。

## 安装

```text
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install fresh-web@vobank
```

需要 `PATH` 中有 Python 3.9+。Claude Desktop（一键安装）和其他 MCP 客户端：[其他安装方式](docs/guide.md#other-ways-to-install)（英文）。

## 工具

| 工具 | 作用 |
|---|---|
| `web_search` | 按类型和时效搜索实时网络，附带日期。 |
| `web_read` | 获取 URL 并返回干净的 Markdown。 |
| `web_research` | 搜索、阅读排名靠前的来源，并返回带引用的原文段落。 |
| `web_verify` | 查找支持和反驳某个论断的证据。 |
| `package_intel` | 你的依赖项的漏洞和版本。 |

## 文档

- [完整指南](docs/guide.md)（英文）：安装选项、参数、配置、限制、故障排查、隐私。
- [示例](docs/examples.md)和[配置](docs/configuration.md)（英文）
- [对比](docs/comparison.md)和[调研质量](docs/research-quality.md)（英文）
- [SECURITY.md](SECURITY.md)：威胁模型与私下报告
- [CHANGELOG.md](CHANGELOG.md)：版本历史

## 许可证

[MIT](LICENSE)
