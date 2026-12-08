# fresh-web

**Claude Code를 위한 최신 웹 접근, 출처 인용 포함. API 키도, 계정도, 텔레메트리도 없고 `pip install`로 설치할 것도 없습니다.**

[English](README.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | [Italiano](README.it.md) | [Español](README.es.md) | [Polski](README.pl.md) | [Türkçe](README.tr.md) | [Русский](README.ru.md) | [Português (Brasil)](README.pt-BR.md) | [Українська](README.uk.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [한국어](README.ko.md)

**웹사이트:** [vobank.github.io/vobank-site](https://vobank.github.io/vobank-site/ko/index.html) — Claude Code용 Vobank 플러그인을 한곳에서

fresh-web은 Claude Code 플러그인이자 Python 표준 라이브러리(3.9+)만으로 작성된 stdio [MCP](https://modelcontextprotocol.io) 서버입니다. 모델에 다섯 가지 도구를 제공하여 실시간 웹 검색, 페이지 읽기, 번호가 매겨진 인용과 날짜가 포함된 원문 발췌 반환을 할 수 있게 합니다.

## 설치

### Claude Code 플러그인으로 (권장)

```text
/plugin marketplace add Vobank/claude-code-autopilot
/plugin install fresh-web@vobank
```

요구 사항: `PATH`에 Python 3.9+ (`python3` 또는 `python`; Windows에서는 `py` 런처도 사용 가능).

### 클론에서 일반 MCP 서버로

```bash
git clone https://github.com/Vobank/fresh-web
claude mcp add fresh-web -- /path/to/fresh-web/launcher/fresh-web
```

Windows에서는 `C:\path\to\fresh-web\launcher\fresh-web.cmd`를 사용하세요. 설정은 `-e`로 전달합니다. 예: `claude mcp add fresh-web -e FRESH_WEB_REGION=de-DE -- /path/to/fresh-web/launcher/fresh-web`

### 기타 MCP 클라이언트

stdio 서버를 실행할 수 있는 클라이언트라면 모두 사용할 수 있습니다. 일반적인 설정:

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

정상 동작 확인(검색 백엔드는 스크레이핑 방식이라 깨질 수 있습니다):

```bash
cd /path/to/fresh-web
PYTHONPATH=. python -m fresh_web doctor
```

## 도구

| 도구 | 기능 |
|---|---|
| `web_search` | 실시간 웹을 검색합니다(`kind`: `web`, `news`, `tech`; `freshness`: `day`, `week`, `month`, `year`). 날짜를 알 수 있으면 결과에 ISO 날짜가 붙습니다. |
| `web_read` | URL을 가져와 HTML, RSS/Atom, JSON, 일반 텍스트, 단순 PDF를 깔끔한 Markdown으로 반환하며 게시/수정 날짜를 포함합니다. 긴 페이지는 `start`로 페이지를 나눕니다. |
| `web_research` | 한 번의 호출로 검색하고, 상위 출처를 병렬로 읽어, 가장 관련성 높은 **원문 그대로의** 구절을 `[n]` 인용과 날짜와 함께 반환합니다. 주제와 무관한 출처는 건너뛰고 다음 결과로 대체합니다. AI 요약은 없으며, 답변은 Claude가 작성합니다. |
| `web_verify` | 사실 주장 하나를 검증합니다. 찬반 출처를 검색해 읽고, 날짜가 포함된 구절을 반환합니다. |
| `package_intel` | 프로젝트의 의존성(Python, npm, Rust, Go 잠금 파일)을 점검합니다. OSV.dev의 알려진 취약점과 날짜가 포함된 권고 링크, 최신 버전, deprecated / yanked 표시를 반환합니다. 패키지 이름과 버전만 전송합니다. [README.md](docs/guide.md#dependency-check)(영어)을 참고하세요. |

명령줄에도 같은 `search`, `read`, `research`가 있으며, `doctor`, `clear-cache`, `--version`도 제공됩니다.

## 보안: 신뢰할 수 없는 콘텐츠

웹 페이지나 검색 엔진이 제어하는 모든 것(본문, 제목, 작성자, 사이트 이름, 리다이렉트 대상, 결과 제목)은 신뢰할 수 없는 것으로 취급됩니다.

- `<untrusted-web-content>` 봉투로 감싸집니다.
- 보이지 않는 문자는 제거되고, URL은 퍼센트 인코딩된 형태로 출력됩니다.
- 프롬프트 인젝션처럼 보이는 줄은 표시됩니다.
- 사설 네트워크 주소는 차단되고, `robots.txt`(RFC 9309)를 준수하며, 모든 요청에는 엄격한 제한 시간이 있습니다.

## 설정

모두 선택 사항이며 환경 변수에서 읽습니다. 범위를 벗어난 숫자는 표시된 범위로 조정됩니다.

| 변수 | 기본값 | 설명 |
|---|---|---|
| `FRESH_WEB_TIMEOUT` | `15` | 요청 1건의 엄격한 제한 시간(2-120초, 리다이렉트 포함). |
| `FRESH_WEB_MAX_BYTES` | `5000000` | 요청당 읽는(및 압축 해제하는) 응답 본문의 최대 크기. |
| `FRESH_WEB_MAX_REDIRECTS` | `5` | 따라가는 리다이렉트 횟수(0-20). 각 단계는 다시 검증됩니다. |
| `FRESH_WEB_ALLOW_PRIVATE` | `0` | localhost / 사설 / 링크 로컬 주소를 허용합니다. 기본값은 꺼짐. |
| `FRESH_WEB_ROBOTS` | `respect` | `respect` 또는 `ignore`: 페이지를 읽을 때 `robots.txt`를 따를지 여부. |
| `FRESH_WEB_RENDER` | `auto` | `auto`: JavaScript로만 내용이 표시되는 페이지(빈 앱 셸)를 로컬 Chrome/Edge 헤드리스 모드로 렌더링합니다. 모든 통신은 주소 필터를 거칩니다. `off`로 끕니다. 브라우저 경로: `FRESH_WEB_BROWSER`. |
| `FRESH_WEB_CACHE` | `1` | 디스크 캐시를 활성화합니다. |
| `FRESH_WEB_CACHE_DIR` | 사용자별 캐시 디렉터리 | 캐시 경로. |
| `FRESH_WEB_CACHE_MAX_MB` | `200` | 캐시 크기 상한(1-100000, 오래된 항목은 정리됨). |
| `FRESH_WEB_READ_TTL` | `3600` | 읽은 페이지를 캐시에서 제공하는 시간(초, 0-2592000, 0이면 비활성화). |
| `FRESH_WEB_SEARCH_TTL` | `900` | 검색 결과 캐시 시간(초, 0-604800, `freshness=day`는 최대 300). |
| `FRESH_WEB_HOST_INTERVAL` | `1.0` | 같은 호스트로의 요청 시작 사이 최소 간격(0-30초). |
| `FRESH_WEB_USER_AGENT` | `fresh-web/<version> (+https://github.com/Vobank/fresh-web)` | 요청과 함께 보내는 User-Agent. |
| `FRESH_WEB_REGION` | `auto`(미설정) | 검색 지역 및 `Accept-Language`(예: `de-DE`). 미설정 또는 `auto`이면 쿼리 언어가 분명할 때 그 언어의 지역에서, 아니면 `en-US`에서 검색합니다. 값을 설정하면 모든 쿼리에 그 값을 씁니다. |
| `FRESH_WEB_WIKI_LANG` | 지역의 언어 부분 | Wikipedia 언어판(예: `de`). |
| `FRESH_WEB_BACKENDS` | 비어 있음(전체) | 백엔드 이름 허용 목록(쉼표로 구분). |
| `FRESH_WEB_DISABLE_BACKENDS` | 비어 있음 | 백엔드 이름 차단 목록(예: `google-news`). |
| `BRAVE_API_KEY` | 비어 있음 | Brave Search를 추가 백엔드로 등록합니다. |
| `TAVILY_API_KEY` | 비어 있음 | Tavily를 추가 백엔드로 등록합니다. |
| `FRESH_WEB_SEARXNG_URL` (또는 `SEARXNG_URL`) | 비어 있음 | 직접 운영하는 SearXNG 인스턴스를 추가합니다(사설 주소도 가능). |
| `FRESH_WEB_FLAG_INJECTION` | `1` | 출력에서 지시문처럼 보이는 줄을 표시합니다. |
| `FRESH_WEB_LOG_LEVEL` | `WARNING` | Python 로그 레벨. 로그는 stderr로 출력됩니다. |

## 개인정보 보호

fresh-web에는 텔레메트리도 계정도 없습니다. 도구 호출에 따라서만 요청을 보냅니다. 쿼리 텍스트는 검색 엔진으로 전송되며, 읽기 시에는 페이지 자체와 각 출처의 `/robots.txt`를 요청합니다. 로컬 캐시는 `python -m fresh_web clear-cache`로 삭제할 수 있습니다.

---

전체 문서: [README.md](README.md) (영어).
