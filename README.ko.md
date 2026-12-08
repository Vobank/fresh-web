# fresh-web

**Claude Code를 위한 최신 웹 접근, 출처 인용 포함. API 키도, 계정도, 텔레메트리도 없고 `pip install`로 설치할 것도 없습니다.**

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**웹사이트:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/ko/index.html) — Claude Code용 Vobank 플러그인을 한곳에서

<p align="center"><img src="docs/screenshots/read-docs-page.png" alt="fresh-web reading the Python 3.14 What's New page: a dated header, then clean Markdown marked as untrusted web content" width="720"></p>

## 기능

- 실시간 웹을 검색합니다(`web_search`). 뉴스, 기술, 최신성 필터를 지원하며 결과에는 ISO 날짜가 붙습니다.
- 모든 URL을 깔끔한 Markdown으로 읽습니다(`web_read`): HTML, RSS/Atom, JSON, 텍스트, 단순한 PDF.
- 한 번의 호출로 조사합니다(`web_research`): `[n]` 인용이 붙은 원문 구절을 제공하며 AI 요약은 없습니다.
- 주장(`web_verify`)과 의존성(`package_intel`, OSV.dev)을 검증합니다.
- 키 불필요, 텔레메트리 없음, 순수 Python 표준 라이브러리만 사용하며 웹 콘텐츠는 신뢰할 수 없는 것으로 취급합니다.

## 설치

```text
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install fresh-web@vobank
```

`PATH`에 Python 3.9 이상이 필요합니다. Claude Desktop(원클릭)과 기타 MCP 클라이언트: [다른 설치 방법](docs/guide.md#other-ways-to-install)(영어).

## 도구

| 도구 | 기능 |
|---|---|
| `web_search` | 종류와 최신성으로 실시간 웹을 검색하고 날짜를 함께 제공합니다. |
| `web_read` | URL을 가져와 깔끔한 Markdown을 반환합니다. |
| `web_research` | 검색하고 상위 출처를 읽어 인용이 붙은 원문 구절을 반환합니다. |
| `web_verify` | 하나의 주장에 대한 찬반 근거를 찾습니다. |
| `package_intel` | 의존성의 취약점과 버전을 알려 줍니다. |

## 문서

- [전체 가이드](docs/guide.md)(영어): 설치 옵션, 매개변수, 설정, 제한 사항, 문제 해결, 개인정보 보호.
- [예제](docs/examples.md)와 [설정](docs/configuration.md)(영어)
- [비교](docs/comparison.md)와 [조사 품질](docs/research-quality.md)(영어)
- [SECURITY.md](SECURITY.md): 위협 모델과 비공개 신고
- [CHANGELOG.md](CHANGELOG.md): 릴리스 기록

## 라이선스

[MIT](LICENSE)
