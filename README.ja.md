# fresh-web

**Claude Code のための、最新で出典付きの Web アクセス。API キー不要、アカウント不要、テレメトリなし、`pip install` も不要。**

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**ウェブサイト:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/ja/index.html) — Claude Code 向け Vobank プラグインをまとめて紹介

<p align="center"><img src="docs/screenshots/read-docs-page.png" alt="fresh-web reading the Python 3.14 What's New page: a dated header, then clean Markdown marked as untrusted web content" width="720"></p>

## 機能

- ライブ Web を検索します（`web_search`）。ニュース・技術・新しさのフィルターに対応し、結果には ISO 形式の日付が付きます。
- 任意の URL をきれいな Markdown として読み込みます（`web_read`）。HTML、RSS/Atom、JSON、テキスト、簡単な PDF に対応。
- 1 回の呼び出しで調査します（`web_research`）。`[n]` の出典付きで原文のまま抜粋し、AI による要約はしません。
- 主張（`web_verify`）と依存パッケージ（`package_intel`、OSV.dev）を検証します。
- キー不要、テレメトリなし、Python 標準ライブラリのみ。Web コンテンツは信頼できないものとして扱います。

## インストール

```text
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install fresh-web@vobank
```

`PATH` に Python 3.9 以上が必要です。Claude Desktop（ワンクリック）やその他の MCP クライアント: [その他のインストール方法](docs/guide.md#other-ways-to-install)（英語）。

## ツール

| ツール | 内容 |
|---|---|
| `web_search` | 種類と新しさを指定してライブ Web を検索し、日付を付けて返します。 |
| `web_read` | URL を取得し、きれいな Markdown を返します。 |
| `web_research` | 検索して上位ソースを読み、出典付きの原文抜粋を返します。 |
| `web_verify` | 1 つの主張を支持・反証する証拠を探します。 |
| `package_intel` | 依存パッケージの脆弱性とバージョンを調べます。 |

## ドキュメント

- [完全ガイド](docs/guide.md)（英語）: インストール方法、パラメーター、設定、制限事項、トラブルシューティング、プライバシー。
- [使用例](docs/examples.md)と[設定](docs/configuration.md)（英語）
- [他ツールとの比較](docs/comparison.md)と[調査の品質](docs/research-quality.md)（英語）
- [SECURITY.md](SECURITY.md): 脅威モデルと非公開での報告
- [CHANGELOG.md](CHANGELOG.md): リリース履歴

## ライセンス

[MIT](LICENSE)
