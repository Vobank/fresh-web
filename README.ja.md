# fresh-web

**Claude Code のための、最新で出典付きの Web アクセス。API キー不要、アカウント不要、テレメトリなし、`pip install` も不要。**

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**ウェブサイト:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/ja/index.html) — Claude Code 向け Vobank プラグインをまとめて紹介

fresh-web は Claude Code プラグインであり、Python 標準ライブラリ（3.9+）のみで書かれた stdio 方式の [MCP](https://modelcontextprotocol.io) サーバーです。モデルに 5 つのツールを提供し、ライブ Web の検索、ページの読み取り、番号付き引用と日付を伴う原文どおりの抜粋の返却ができます。

## インストール

### Claude Code プラグインとして（推奨）

```text
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install fresh-web@vobank
```

要件：`PATH` 上に Python 3.9+（`python3` または `python`。Windows では `py` ランチャーも使えます）。

### クローンから、通常の MCP サーバーとして

```bash
git clone https://github.com/Vobank/fresh-web
claude mcp add fresh-web -- /path/to/fresh-web/launcher/fresh-web
```

Windows では `C:\path\to\fresh-web\launcher\fresh-web.cmd` を使用してください。設定は `-e` で渡せます。例：`claude mcp add fresh-web -e FRESH_WEB_REGION=de-DE -- /path/to/fresh-web/launcher/fresh-web`

### その他の MCP クライアント

stdio サーバーを起動できるクライアントなら動作します。汎用の設定例：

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

動作確認（検索バックエンドはスクレイピングのため、動かなくなることがあります）：

```bash
cd /path/to/fresh-web
PYTHONPATH=. python -m fresh_web doctor
```

## ツール

| ツール | 内容 |
|---|---|
| `web_search` | ライブ Web を検索します（`kind`：`web`、`news`、`tech`、`freshness`：`day`、`week`、`month`、`year`）。日付が分かる場合は ISO 形式で付きます。 |
| `web_read` | URL を取得し、HTML、RSS/Atom、JSON、プレーンテキスト、簡易 PDF をクリーンな Markdown にして返します（公開日・更新日付き）。長いページは `start` でページ分割されます。 |
| `web_research` | 1 回の呼び出しで、検索し、上位ソースを並列に読み、最も関連性の高い**原文どおり**の箇所を `[n]` 形式の引用と日付付きで返します。主題と無関係なソースはスキップされ、次の結果で置き換えられます。AI による要約は行いません。回答を書くのは Claude です。 |
| `web_verify` | 事実に関する1つの主張を検証します。賛否両方の情報源を検索して読み、日付付きの抜粋を返します。 |
| `package_intel` | プロジェクトの依存関係（Python、npm、Rust、Go のロックファイル）を確認します。OSV.dev の既知の脆弱性（日付付きのアドバイザリリンク）、最新バージョン、deprecated / yanked フラグを返します。送信するのはパッケージ名とバージョンのみです。[README.md](docs/guide.md#dependency-check)（英語）を参照。 |

コマンドラインにも同じ `search`、`read`、`research` があり、加えて `doctor`、`clear-cache`、`--version` が使えます。

## セキュリティ：信頼できないコンテンツ

Web ページや検索エンジンが制御するもの（本文、タイトル、著者、サイト名、リダイレクト先、検索結果のタイトル）はすべて信頼できないものとして扱われます。

- `<untrusted-web-content>` エンベロープで囲まれます。
- 不可視文字は除去され、URL はパーセントエンコードして出力されます。
- プロンプトインジェクションに見える行にはフラグが付けられます。
- プライベートネットワークのアドレスはブロックされ、`robots.txt`（RFC 9309）が尊重され、すべての取得に厳格なタイムアウトがあります。

## 設定

すべて任意で、環境変数から読み込まれます。範囲外の数値は示された範囲に丸められます。

| 変数 | 既定値 | 意味 |
|---|---|---|
| `FRESH_WEB_TIMEOUT` | `15` | 1 回の取得の厳格なタイムアウト（2-120 秒、リダイレクト含む）。 |
| `FRESH_WEB_MAX_BYTES` | `5000000` | 1 回の取得で読み込む（および展開する）レスポンス本文の最大サイズ。 |
| `FRESH_WEB_MAX_REDIRECTS` | `5` | 追従するリダイレクト数（0-20）。各ホップは再検証されます。 |
| `FRESH_WEB_ALLOW_PRIVATE` | `0` | localhost／プライベート／リンクローカルアドレスを許可します。既定ではオフ。 |
| `FRESH_WEB_ROBOTS` | `respect` | `respect` または `ignore`。ページ読み取り時に `robots.txt` を尊重するか。 |
| `FRESH_WEB_RENDER` | `auto` | `auto`：JavaScript でしか内容が表示されないページ（空のアプリシェル）を、ローカルの Chrome／Edge のヘッドレスモードで描画します。通信はすべてアドレスフィルターを経由します。`off` で無効。ブラウザーのパス：`FRESH_WEB_BROWSER`。 |
| `FRESH_WEB_CACHE` | `1` | ディスクキャッシュを有効にします。 |
| `FRESH_WEB_CACHE_DIR` | ユーザーごとのキャッシュディレクトリ | キャッシュの保存先。 |
| `FRESH_WEB_CACHE_MAX_MB` | `200` | キャッシュサイズの上限（1-100000。古いエントリは削除されます）。 |
| `FRESH_WEB_READ_TTL` | `3600` | 読み取ったページをキャッシュから返す秒数（0-2592000。0 で無効）。 |
| `FRESH_WEB_SEARCH_TTL` | `900` | 検索結果をキャッシュする秒数（0-604800。`freshness=day` では最大 300）。 |
| `FRESH_WEB_HOST_INTERVAL` | `1.0` | 同一ホストへのリクエスト開始の最小間隔（0-30 秒）。 |
| `FRESH_WEB_USER_AGENT` | `fresh-web/<version> (+https://github.com/Vobank/fresh-web)` | リクエストで送信する User-Agent。 |
| `FRESH_WEB_REGION` | `auto`（未設定） | 検索リージョンと `Accept-Language`（例：`de-DE`）。未設定または `auto` の場合、クエリの言語が明確ならその言語のリージョンで検索し、そうでなければ `en-US`。値を設定するとすべてのクエリでその値を使います。 |
| `FRESH_WEB_WIKI_LANG` | リージョンの言語部分 | Wikipedia の言語版（例：`de`）。 |
| `FRESH_WEB_BACKENDS` | 空（すべて） | バックエンド名の許可リスト（カンマ区切り）。 |
| `FRESH_WEB_DISABLE_BACKENDS` | 空 | バックエンド名の拒否リスト（例：`google-news`）。 |
| `BRAVE_API_KEY` | 空 | Brave Search を追加バックエンドとして加えます。 |
| `TAVILY_API_KEY` | 空 | Tavily を追加バックエンドとして加えます。 |
| `FRESH_WEB_SEARXNG_URL`（または `SEARXNG_URL`） | 空 | 自分の SearXNG インスタンスを追加します（プライベートアドレスでも可）。 |
| `FRESH_WEB_FLAG_INJECTION` | `1` | 出力中の指示のように見える行にフラグを付けます。 |
| `FRESH_WEB_LOG_LEVEL` | `WARNING` | Python のログレベル。ログは stderr に出力されます。 |

## プライバシー

fresh-web にはテレメトリもアカウントもありません。リクエストはツール呼び出しに応じてのみ送信されます。クエリ文字列は検索エンジンに送られ、読み取り時はページ自体と各オリジンの `/robots.txt` が取得されます。ローカルキャッシュは `python -m fresh_web clear-cache` で削除できます。

---

完全なドキュメント：[README.md](README.md)（英語）。
