# Changelog

All notable changes to this project are documented in this file.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed
- The search circuit breaker records two blocks that arrive at the same moment (parallel backends) as two: its
  read-modify-write is locked.
- DuckDuckGo region codes that are not `<country>-<language>`: `ja-JP` is sent as `jp-jp` (was `jp-ja`), `ko-KR` as
  `kr-kr`, `en-GB` as `uk-en`, `zh-TW` / `zh-HK` as `tw-tzh` / `hk-tzh`, Norwegian as `no-no`, `sl-SI` as `sl-sl`,
  Arabic as `xa-ar`, `es-US` as `ue-es`, `ca-ES` as `ct-ca`, `es-419` as `xl-es`; `zh-SG` (no DuckDuckGo region) as no
  region. The old codes are not DuckDuckGo regions. Google News editions are requested as Google names them
  (`CN:zh-Hans`, `TW:zh-Hant`, `BR:pt-419`, `PT:pt-150`, Latin America `es-419`) instead of through a redirect.
- Search resilience: a backend that answers with a bot challenge or HTTP 403/429 (DuckDuckGo after about 15 queries in
  5 minutes) now goes into a circuit breaker: 10 minutes of rest, doubling per further block up to an hour, cleared by
  a success, kept in the cache directory so that server processes share it. A resting backend is skipped without a
  request instead of being hit by every search. `doctor` prints each backend as `ok`, `cooling until HH:MM` or
  `failing`.
- New second general web engine, Bing web results (HTML, `bing-web`; Mojeek served a captcha and Brave wraps every
  link in an opaque redirect). It runs when DuckDuckGo fails or `web`/`tech` results are thin, before Wikipedia, so
  "Firefox release this week" no longer ends in Wikipedia's version history.
- A degraded answer (a primary backend failed, only a fallback answered) is labelled `Degraded:` in `web_search` and
  `web_research` output and cached for 60 seconds at most instead of the normal TTL.
- `package_intel`: `--index-url`, `-i`, `--extra-index-url` (requirements), `index-url` / `extra-index-url` (pip.conf),
  `[[tool.uv.index]]` / `[[tool.poetry.source]]` and `.npmrc` `registry=` lines are honoured: packages of an ecosystem
  with a custom index (or of a custom npm scope) are treated as private and never sent to PyPI, npm or OSV.dev.
- `bing-web` results must share at least a third of the query's content terms in title + snippet (Bing pads thin queries
  with decoys); all dropped counts as "answered nothing", not a block. Its date filter was inert, so it no longer
  claims native freshness; a captcha served with HTTP 200 now starts the cooldown. Cooldown arithmetic is overflow-safe
  and a stored `until` is clamped to one hour; a block older than a day no longer doubles a new cooldown.
- Private-index detection also sees `-ihttps://...` and inline `[tool.uv] index = [{ url = ... }]`; shell-only settings
  (`PIP_INDEX_URL`, npm environment variables) are not visible to the server.
- `web_verify`: a passage about an alpha/beta/rc/preview release no longer counts as supporting a claim that the final
  release happened (labelled unclear).
- `web_research` with `kind=auto` also searches news for "this week", "today", "news", "latest" questions, and
  falls back to news when web search returns nothing.
- `web_research` with a question in a non-Latin script (Russian, Japanese, Chinese, Korean, Arabic...) no longer drops
  the English pages of the project the question names: a page in another script on the named thing's own site
  (python.org, devguide.python.org for «Какая последняя стабильная версия Python») is checked for the question's
  Latin-script names and numbers only, since it cannot contain the question's own words. Other sites, and pages in the
  question's language, keep the usual key-term check. The question's script is decided as for the search region (most
  of its letters, or its function words: «Как настроить nginx reverse proxy»); an English question with one foreign
  word ("Python Москва meetup 2026") keeps the usual check.
- `web_research` with a Russian or Ukrainian question that writes a program's or product's name in Cyrillic
  («последняя стабильная версия питона», «пайтоні», «джаву», «джанго») no longer drops that thing's English
  pages (python.org, devguide.python.org, blog.python.org) as off-topic: a short list of such names (about 80: Python,
  Java, Linux, Windows, Node.js, Rust, Kotlin, Django, iPhone...) with their case forms counts like the name in
  Latin letters, so on the thing's own site (also rust-lang.org, nodejs.org, kotlinlang.org, djangoproject.com) the page
  is checked for the name as it writes it and the question's other names and numbers, and its passages with the name
  are quoted. Ordinary words are not names, even where a site has that name («код» and code.org, «правда» and
  pravda.sk, «опера», «сигнал», «докер»), and pages in the question's own script are judged as before. A few names on
  the list are everyday words too (питон, котлин, перл, андроид, флаттер, нода: known collisions, documented); «телеграмма»
  (a telegram) is not Telegram; «віндовс» and «тимс» never anchor to a site and only count as another name on a
  platform. Katakana names (パイソン) are not covered.
- Cross-script relevance filter, reviews #8-10: a messenger named in a forum title of another site (discuss.python.org,
  "Telegram bot with asyncio") counts; on a platform's page a platform or messenger name never does, even when the
  title is about both (known limit, HEAD dropped those too; an exception for it was tried and removed after three
  reviews each found a bypass). desktop.github.com, cli.github.com, create.roblox.com and /blog on Discord and Figma
  are the platforms' own pages.
- Cross-script relevance filter, review #12: on a platform's users' pages (and a forum of the thing's own site) the
  platform's name is no longer a free point, so the question's version is checked there again («Обзор iPhone 17 на
  ютубе» does not take "iPhone 16 review - YouTube"). A name in Latin letters gets the sites its Cyrillic spelling has
  ("Firefox" on support.mozilla.org, "ChatGPT" on help.openai.com, "Steam" on help.steampowered.com, "Rust" on
  blog.rust-lang.org). "Mac" matches "macOS"; a year given as a date («в 2026 году», "2026年") is not looked for on
  the named site, a version still is.
- Cross-script relevance filter, review #13, one rule instead of more special cases: the named site or platform makes
  a page more relevant only when the page has every version-like number of the question (every number but a generic
  one such as "4K" and a year given as a date); otherwise the page is judged as on any other site. «Обзор Samsung
  Galaxy S25 на ютубе» no longer takes "Samsung Galaxy S24 review - YouTube", nor «Что нового в Ubuntu 24.04 LTS?»
  "Ubuntu 22.04 LTS released" on ubuntu.com (also Unreal Engine 5.5/5.4, Spring Boot 3.4/3.3, Kotlin 2.3/2.1,
  Unity 2022/2023.2, RTX 5090/4090, iPhone 17/16). A year right after a name in Latin letters or next to «версии»,
  «выпуска», «версії» is an edition or a version, not a date ("CES 2026 года", "FIFA 2026 года", «Office в 2021
  версии»); «в 2024-м году», «с 2024-го года» are dates. «ноды», «ноди» are no longer Node.js (mostly the plural,
  nodes: «Ноды в блендере»; the genitive «версия ноды» is a known miss). "mac" in any case is the name Mac.
- Cross-script relevance filter, review #14, the same rule carried further: a year right after a name in Cyrillic (in
  any case form) is a model year like one after a Latin name («Какой телевизор самсунг 2024 года выбрать» no longer
  takes "2022 QLED 4K TVs" on samsung.com; also леново, нвидиа, хуавей, иксбокс), and a year the question also writes
  as a version («Unity 2023 LTS вышла в 2023 году?») stays required. On the thing's own site its name is required but no
  longer a free point («Как запустить Python скрипт в Docker на Windows» needs Docker on python.org). A maker's site
  wider than the product counts only on the product's part of it: support.mozilla.org and www.mozilla.org/…/firefox/
  for Firefox, help.openai.com and openai.com/chatgpt/ for ChatGPT, www.epicgames.com/fortnite/ for Fortnite; not MDN,
  foundation.mozilla.org or blog.mozilla.org. discourse.*, ask.*, talk.* and bbs.* are forums. On a platform or forum
  the other name must be in the title as a name is written: "Windows", "Teams", "Friends" with a capital letter or in an
  identifier ("python/cpython"), not "clean windows", "NBA teams", "Tkinter window" (known miss: a title starting with
  the everyday word, "Unity in diversity speech"). раст/Rust (the game) on rust-lang.org is documented as a known
  collision, like питон. `_date_years` is linear on long runs without spaces ("2024г," × 8000).
- A platform's own name no longer makes every page of the platform on-topic for a question in a non-Latin script:
  «Как удалить репозиторий на GitHub/гитхабе?» is not answered by github.com/someone/recipes, nor «Что пишет
  Wikipedia о Чернобыле?» by the article on Monty Python (wikipedia, youtube, google, github and *.github.io, reddit,
  medium, wordpress, roblox, chatgpt, figma, discord, amazon, apple, microsoft and other hosts of other people's
  pages). The question must name something else there (a name from the list, or a capitalised word in Latin letters
  such as "Python" or "iPhone"; not a number or a generic word such as "HD", "PDF", "Online", "MP3", "Full HD", "4K"
  or "4К"), in the page's title, not only in its body or description ("Join my Discord", "Our Telegram channel" are on
  every video), and not the name of a platform or messenger (Discord, Telegram, Twitch...) or a product of the platform
  the page is on (YouTube Shorts, Instagram Reels, GitHub Copilot, Discord Nitro); it is then looked for too. Forums and
  mailing lists on the thing's own site (discuss.python.org, mail.python.org, lore.kernel.org, community.intel.com/t5/…)
  need such another name too, except a project's announcement list (debian-announce, python-announce), and generic words are not looked for on the
  thing's own site («Как скачать питон на PC?» keeps python.org/downloads). The platform's own pages about itself still count (docs.github.com, help.steampowered.com, Wikipedia's "Help:"
  pages, YouTube's own paths such as /premium, the download, release notes, pricing and plan pages of Discord, Figma,
  Spotify, Roblox and ChatGPT such as discord.com/download, spotify.com/us/premium), except on google, microsoft, apple, amazon and yandex, which make many
  products, and on the subdomains of medium, wordpress, substack and weebly, whose users name their own. Wikipedia's
  project pages ("Wikipedia:", "WP:", "Википедия:": help desks, noticeboards, the Signpost) count like its articles. A
  product's maker's site is not the product's site («айфон» on apple.com), unless it is mostly about that product
  (mozilla.org for фаерфокс, openai.com for чатгпт, epicgames.com for фортнайт); a site name of one or two letters
  counts only on its known domain (go.dev, mi.com; not go.com, comune.mi.it).
- A name glued to a dotted version ("python3.14", "gpt-4.5", "v2.1") is matched as the name and the version
  ("Python 3.14"); "mp3", "ipv6", "python3" stay whole. Full-width letters and digits ("３．１４") read as ASCII.
- `web_research` passages no longer spend the `max_chars` budget on boilerplate: a paragraph repeated word for word (a
  live blog's "Key events" list shown twice), the blocks the HTML extraction finds to be mostly links (three or more
  links making up 80 % of a list's or section's text: tag lists, "More on this story" teaser cards, whose link is an
  empty `<a aria-label>` over the headline, "See also" link lists) and an empty heading at the very end are left out.
  Text shape alone is not used: short lists of the article's own (ingredients, references, a changelog's "Fixed"),
  lists of linked API names (`heapify_max()`) and lists with a link in each item (python.org's release list) stay;
  text without HTML (PDF, plain text) only loses repeated paragraphs. Only lists, paragraphs and heading-less,
  list-less containers qualify, never half of the main content; a headline-plus-summary card is content; when the
  blocks of links exceed 35 % of a page's text (an index, a list of lists) only those at its start and end go, and a
  page is never emptied.
- `tools/call` before `initialize` is rejected (error -32002); the garbled server instructions sentence is fixed;
  `Accept-Language` no longer lists `en` twice; the README counts five tools; the plugin description names
  `web_verify` and `package_intel`; library log records no longer leak into test output.

### Security
- Sanitizer: joiners (ZWJ/ZWNJ) and variation selectors are judged against the output being built, not the original
  text: at most one joiner between two ordinary non-ASCII characters, a variation selector only directly after an
  ordinary character (one per character). Selector/filler chains such as "e FE04 ZWJ FE08 ZWJ ... e" can no longer
  carry hidden data. Every stripped format character (U+200B, U+1D173...) now counts toward the
  "[hidden characters removed]" note (soft hyphen and LRM/RLM excepted).
- Extraction: text hidden by simple `<style>` rules (`.class`, `#id`, `tag.class`; at-rules skipped; size and rule
  count capped) or by extended inline rules (zero font size, off-screen offsets, `scale(0)`, `opacity:0`, `clip`,
  `clip-path`, zero height with `overflow:hidden`, text colour equal to background) is dropped, with a note
  "[hidden page text removed: N chars]". Screen-reader-only labels (`sr-only`...) are dropped and counted too.

### Added
- Per-query search region. With `FRESH_WEB_REGION` unset (new: or `auto`), a query is searched in the region of
  the language it is written in when that is certain (`search/locale.py`). A non-Latin script decides when it is the
  clear majority of the letters or has words only its speakers write (Japanese or Korean particles and endings,
  not a katakana or hangul name next to English; Chinese function characters; Cyrillic function words: "Как настроить nginx reverse proxy"): Cyrillic `ru-RU` / `uk-UA` (ї є ґ, "що", "з") /
  `bg-BG`, kana or Japanese-only kanji `ja-JP`, hangul `ko-KR`, Han with Chinese-only forms or function characters
  `zh-CN` / `zh-TW`, Arabic, Hebrew, Greek, Thai. A Latin-script question needs an own function word and a clear lead
  over every other language; shared words ("que", "por", "la") are never own evidence (`de-DE`, `fr-FR`, `es-ES`,
  `pt-BR`, `it-IT`, `pl-PL`, `tr-TR`). An English frame ("Who is Зеленский", "… meaning", "… lyrics", "… speech"),
  Han text Chinese and Japanese share, es/fr and es/pt ties, Belarusian, Persian, Hindi and Serbian/Kazakh text with
  letters Russian lacks keep `en-US`. A non-Latin query that also names something in Latin letters («Какая последняя
  версия Python») asks DuckDuckGo in its own region and then in `en-US` (one request to the endpoint that answered,
  within the time left, not while DuckDuckGo was blocked recently), merged rank by rank, so English official docs stay
  in the answer; a block on the second request rests DuckDuckGo, and an answer whose second request failed is cached
  for 60 seconds. Bing web, Bing/Google News and SearXNG use the query's region; domain-scoped searches ask one region.
  The search cache key includes the region(s). An explicitly configured region is used for every query, as before.
  The README examples now show `"FRESH_WEB_REGION": "auto"`. `FRESH_WEB_REGION` is normalised (`de_DE` -> `de-DE`,
  `zh-Hant-TW` -> `zh-TW`, `de` -> `de-DE`); `wt-wt` is DuckDuckGo's no-region and gives Bing no market and news /
  `Accept-Language` en-US; an unusable value means auto. `doctor` prints the region mode and any note. Tool
  descriptions say that the query's language picks the region, and what `web_research` `kind=auto` adds.
- `web_research`: for "latest version of X" questions ("latest Python version", "latest Node.js release", "most recent
  version", and Russian, Ukrainian, German, French, Spanish, Portuguese, Italian, Polish, Turkish, Chinese, Japanese,
  Korean phrasings), a host's releases / download / changelog page (not a press or news path) wins a title tie for that
  host's first reading slot. Search ranking itself is unchanged. "latest album/movie release", "release from …" and
  "current version of the …" do not count.
- `package_intel` tool: dependency vulnerabilities and versions with dated citations. Reads `requirements*.txt` /
  `constraints*.txt`, `pyproject.toml` (PEP 621, PEP 735 groups, Poetry tables), `poetry.lock`, `uv.lock`,
  `Pipfile.lock`, `package-lock.json` / `npm-shrinkwrap.json` (v1-v3), `Cargo.lock` and `go.sum` (with `go.mod`) from
  an absolute `path` (a project directory, not recursive, or one file) or from `content` + `filename`; sizes are
  bounded and only names and versions matching strict per-ecosystem patterns are kept. Per package: version in use
  vs latest stable, deprecated (npm message, Go `// Deprecated:`), yanked (PyPI, crates.io), retracted (Go),
  "Inactive" classifier (PyPI), and OSV.dev advisories (one `querybatch` call per 1000 packages, then the advisory
  documents): id with CVE alias (duplicates such as GHSA/PYSEC pairs folded), severity with the CVSS 3.x base score
  computed locally, published/modified dates, fixed version and the `osv.dev` URL. Direct dependencies come first;
  output is grouped (vulnerable, deprecated/yanked, outdated, not fully checked, unpinned, fine), budgeted by
  `max_chars` and enveloped as untrusted. Requests go through the shared fetcher with the fresh-web User-Agent,
  paced at most 10 per second per API host, on small worker pools under a 60-second call budget; the crates.io
  sparse index is used instead of the rate-limited crates.io API. Cached: registry data 6 h, OSV answers 1 h,
  advisory documents by (id, modified) a week. Packages from private registries/indexes and `GOPRIVATE` modules are
  never sent; a failed OSV query is reported as unknown. CLI: `python -m fresh_web packages <path>`. Repository
  archive status is not checked (no cheap keyless source).
- `web_verify(claim, max_sources=5)`: checks one claim against the live web. It runs 2-3 searches (the claim, its
  entities/numbers/dates, a contrasting query), reads the top sources through the existing reader, and returns
  verbatim passages labelled `supports` / `contradicts` / `unclear` by lexical rules only (numbers, years, months and
  negation agreement; hedged wording, reference lists and tables stay unclear or are skipped; no model calls), each
  with URL and date inside an untrusted-content envelope. The evidence summary counts sources and never claims
  certainty. New `fresh_web/verify.py`; tests in `tests/test_verify.py`.
- JavaScript fallback for app-shell pages (`FRESH_WEB_RENDER=auto`, the default; `off` disables it). When an HTML page
  yields almost no text and looks like an empty JavaScript app (an empty `#root` / `#app` / `#__next` / `<app-root>`
  mount point, an "enable JavaScript" notice, or nothing but a front-end bundle), `web_read` and `web_research` render
  it once more with a locally installed Chrome, Edge or Chromium (`--headless=new --dump-dom`, virtual-time budget) and
  extract the rendered DOM; a note says so. Pages with a password field, a meta refresh or a bot challenge are never
  rendered, and every other page takes exactly the old path (no browser is looked for or started). Without a browser
  the page is read as before, with a hint.
  - All browser traffic goes through a proxy on `127.0.0.1` (random port, alive for one render) that applies the
    NetGuard policy to every `CONNECT` and plain-http request: resolve once, refuse non-public addresses, connect to
    the checked address. Loopback is not bypassed (`--proxy-bypass-list=<-loopback>`), QUIC is off, WebRTC may not use
    non-proxied UDP. Plain-http requests are forwarded one per connection (`Connection: close`).
  - Fresh temporary profile (deleted afterwards; downloads stay inside it), no extensions, sync, first-run or
    background networking, sandbox always on. A hard deadline (`FRESH_WEB_TIMEOUT`) kills the whole process tree (Job
    object on Windows, process group on POSIX); output capped at `FRESH_WEB_MAX_BYTES`, proxy traffic capped, at most
    two renders at once.
  - Browser discovery: `FRESH_WEB_BROWSER`, then Chrome, Edge and Chromium in their standard Windows, macOS and Linux
    install locations, then `PATH` (on Windows only an `.exe` is accepted). `doctor` prints the browser used.
  - The browser's proxy is public-only even with `FRESH_WEB_ALLOW_PRIVATE=1` (which only widens fresh-web's own
    fetches); a page on a non-public address is returned unrendered, with a note. Nothing is rendered under
    `include_domains` / `exclude_domains` (the browser fetches the URL itself and could leave the scope, or reach a
    host whose `robots.txt` was never read). A render is dropped, with a note, when the proxy never saw the browser
    (an enterprise browser policy may override the proxy: such policies are looked for at discovery, Windows registry
    and Linux policy files, and disable rendering, shown by `doctor`), when the page host's own request was refused or
    failed or (plain http) answered HTTP 400 or more, when the DOM is the proxy's own error text, when the DOM has a
    `<base>`, canonical link or meta refresh to another site that the fetched shell did not already have (subdomains
    count as the same site), or when none of the fetched shell's specific script/link values is left in it (compared as
    parsed attributes, so `&amp;` is no problem; generic values such as `/` or `favicon.ico` are ignored); a navigation
    that avoids all of that is not detectable over https and is documented in SECURITY.md.
  - Fetch and render share one `FRESH_WEB_TIMEOUT`: the render gets what the fetch left, and slot wait, start-up, the
    run, the kill and the cleanup fit in it (the kill and cleanup waits share one deadline; the proxy stop and a
    locked profile directory finish in the background). A render that failed for a transient reason (timeout, busy
    slots, a failing page host) is not cached; a deterministic outcome (no usable browser, a private page, a rejected
    navigation) is cached with its note. Scoped reads and `FRESH_WEB_RENDER=off` reads have separate cache entries. A
    profile directory that cannot be created is a render failure (the page is still returned as fetched).
  - Profiles live in a private per-user directory (`fresh-web-<uid>` created 0700 and ownership-checked on POSIX;
    if that name is unusable, e.g. pre-created by another user, a fresh private `mkdtemp` directory is used);
    the stale-profile sweep runs once, before a slot is taken, makes one attempt, touches only the user's own
    directories and never follows a symlink. On Windows the browser is started suspended and joins the kill-on-close
    Job object before it can start a child. The refusal note counts only non-public refusals.
  - Review round 3: a render that may not have finished (the browser hit its time limit, the DOM is empty or almost
    empty, or a request of the page got no answer: a slow page host or CDN) is transient and never cached, whatever
    its text looks like; only clearly deterministic outcomes are cached. Transience is an explicit field of the error,
    not a guess from its message. For plain http, any redirect of the page's document request is a dropped render (the
    fetch already followed redirects), the document request is matched by its percent-decoded path, the first request
    for it counts, and a missing record fails closed. Proxy policies are checked in all known places whatever the
    browser is (Windows: Chrome, Chromium, Edge, Brave, Vivaldi keys; Linux: also `/etc/chromium-browser` and
    `/etc/brave`). Outcomes caused by this machine (no browser, a policy) are no longer cached. The same-site test
    ignores IP literals and treats a built-in list of shared hosting suffixes (`github.io`, `vercel.app`, ...) as
    separate sites per tenant. The fallback `mkdtemp` profile root is removed after use and swept later.
  - Review round 4: Chrome's HTTPS upgrades are switched off (`HttpsUpgrades`, `HttpsFirstBalancedModeAutoEnable`,
    `HttpsFirstModeV2ForTypicallySecureUsers` and related features in `--disable-features`), so an http-only host whose
    port 443 answers no longer yields an empty dump, and a plain-http page is loaded over plain http. A plain-http page
    with no request at all for its host and port in the proxy record (the browser loaded it over https anyway, or went
    elsewhere) is dropped, so the redirect, HTTP 400+ and missing-record checks cannot be skipped; that is
    deterministic for a finished render and transient only for an unfinished one. The proxy skips 1xx interim heads
    (100, 101, 103 Early Hints; at most 8, passed on to the browser; 101 too, as Upgrade is stripped from forwarded
    requests and WebSockets use CONNECT; more than 8 is deterministic) and records the final status, so `103` or `101`
    then `302` or `404` is a dropped render. The status line must be exactly three digits. The response head deadline
    bounds each read (worst case the deadline, not twice the idle timeout). Plain-http pages on HSTS-preloaded TLDs
    (`.app`, `.dev`, `.page`, plus `.foo`, `.new`, `.bank`, `.insurance`, `.day`, `.esq`, `.mov`, `.zip`, `.nexus`, `.phd`, `.prof`, `.boo`, `.rsvp`, each checked against Chromium's preload list) cannot be rendered (Chrome upgrades them internally): a deterministic, cached outcome. A `CONNECT` to the page's host and port is never read as the plain-http document request: an http page with only tunnels on record was loaded over https (HSTS on a non-default port) and fails closed, deterministically. Interim heads are forwarded without `Connection` / `Upgrade`. A render that added text but did not finish loading (time limit, unanswered request)
    gets the note "rendered page may be incomplete: ..." and is not cached. A finished render of an empty or
    near-empty page is a result (cached as "no more text"); only an unfinished one is transient. The shared-suffix
    list gained `gitlab.io`, `workers.dev`, `wordpress.com`, `onrender.com`, `fly.dev` and `glitch.me` (other shared
    suffixes are still treated as one site).
  - The proxy rejects bare CR/LF in header lines, more than one or a non-numeric Content-Length, and
    Transfer-Encoding together with Content-Length.
  - Review round 9: every markup scan of the render path is linear. Chrome dumps the text of `<xmp>`, `<noscript>`,
    `<iframe>`, `<noembed>` and `<noframes>` unescaped, so a page controls raw markup in the DOM: the "near-empty DOM"
    check (a `<(script|style|head|template)\b.*?</\1>` regex) took 62 s on 49,500 `<script ` openers while holding
    the GIL, which froze the whole server, and its `<[^>]*>` pass took about as long on 400 KB of `<`; it now finds each
    end tag once per kind and remembers it, and strips tags only up to the last `>` (0.1 s and 0.03 s). The app-shell
    heuristic, the shell fingerprint and the base / canonical / refresh targets scan tag by tag (a tag's attributes end
    at the next `>`, as in an HTML tokenizer) instead of retrying windowed regexes at every opener (`<div id=root ` ×
    30,000: 0.55 s → under 0.01 s; 200 meta tags with 2,000-letter attribute names: 8 s → 0.01 s). The DOM's
    script / link values are read by a one-pass tokenizer instead of html.parser (400 KB of `<`: 0.5 s → 0.02 s), which also
    skips the raw text of `<xmp>`, `<noscript>`, `<iframe>`, `<noembed>`, `<noframes>`, `<textarea>` and `<title>` as
    well as script, style and comments, so tags a page wrote there are not taken for its own. Tests bound each scan on
    400 KB of adversarial input to 0.5 s.
  - On Windows the Job object also caps the memory the browser's whole process tree may commit
    (`FRESH_WEB_RENDER_MAX_MEM_MB`, default 2048, 0 = no cap, at least 256): a page that allocates past it fails the
    render with a note (deterministic, cached) instead of paging the machine; checked against Chrome (a 6 GB page
    fails in about 2 s, normal pages render as before). No cap on POSIX (see SECURITY.md).
- Domain scoping: `web_search` and `web_research` accept `include_domains` and `exclude_domains` (up to 10
  hostnames each; a domain matches itself and its subdomains, never look-alikes such as `evilpython.org`;
  exclusion wins). The command line has `--include-domain` / `--exclude-domain` for `search` and `research`.
  - Host names follow IDNA2008 (`straße.de` is not `strasse.de`) and are compared in their ASCII (punycode) form. The
    punctuation IDNA2008 allows in context is accepted (Catalan middle dot in `il·lustracio.cat`, katakana middle dot,
    Greek keraia, Hebrew geresh and gershayim); the katakana long-vowel mark allows no middle dot, and Arabic-Indic
    and extended Arabic-Indic digits may not be mixed in one label. A name with a character a hostname cannot have
    (soft hyphen, ZWJ/ZWNJ, backslash, "%", space, ...) is rejected with the character named, not silently cleaned;
    an IP address gets a clear error, and IPv6 addresses are left to the address check. One trailing dot is dropped
    before connecting, as browsers do (`example.com.` is fetched from example.com); a second one is an empty label.
  - The fetcher connects to exactly the host the scope checked. Every URL's host (also for `web_read`) is converted
    once, with the mapping browsers apply, to the IDNA2008 ASCII form, and that name goes to the connection, the
    address check, SNI and the Host header, so full-width or soft-hyphen look-alikes of an excluded host cannot
    reach it. A non-ASCII result host is also judged in Python's IDNA2003 reading: excluded if either reading is
    excluded, included only if both are.
  - `web_research` checks every redirect hop of a page read, and of its robots.txt request, against the scope before
    contacting it, so an excluded host and its robots.txt are never asked for. A page that redirects outside the scope
    is listed as unread ("redirected outside the domain scope") and never cited. A robots.txt that redirects out of
    scope is not treated as unavailable: the host is skipped for the rest of that call and its pages are listed under
    failures ("robots.txt redirected outside the domain scope: … is skipped for this research call"). A request
    without that scope still reads it.
  - Engines that support it get `site:` / `-site:` in the query (DuckDuckGo one query per site, up to 3, run one after
    another and the finished ones returned after 12.5 s; Bing News, Google News and Brave `(site:a OR site:b)`; Tavily
    its `include_domains` / `exclude_domains` parameters); Wikipedia is skipped when it cannot match. Results are
    always post-filtered, `web_research` filters candidates before reading, and an empty scoped result says why (how
    many results were filtered out, or that every included domain is excluded). When some of a backend's per-site
    queries fail or time out, its entry under "Failed" says so ("2 of 3 site queries failed or timed out: …; results
    are incomplete") and the outcome is not cached. The search cache key does not depend on the order of the domains.
- `web_research` relevance, measured with the offline benchmark below. The rules that ship:
  - inflected and derived words match by a shared beginning of 5+ letters and three quarters of the word (Turkish
    paneli ~ panelleri, Polish fotowoltaika ~ fotowoltaiczna, Portuguese descobriu ~ descobrimento; a shorter page
    word only as the term without a final vowel, so nüfusu ~ nüfus but capital is not capita), and Arabic ta marbuta
    before a pronoun suffix or plural (رواية ~ روايته); names get no stem rule (Indiana is not Indian, Colombia not
    Columbia);
  - words that frame a question rather than name its topic are not required: time units (year, season, год, yıl, …)
    while two other terms are left, frame verbs ("para qué sirve", "что означает", "à quoi sert", "What is X used
    for?") while one is left, so "¿Para qué sirve el ibuprofeno?" asks only for ibuprofeno; each language's words
    apply only to a question in that language (Spanish "usa" does not drop the USA from an English question), the
    question's names are never frame words, and English "used", "matter" and "mean" stay topic words except in a
    question ending in "used for"; in a German question the lower-case word after the question word ("Wie hoch ist
    …", "Was verdient …") frames it too;
  - "how does X work" does not require the work verb, also in Chinese (如何工作), Korean (어떻게 작동하나요) and Arabic
    (كيف تعمل);
  - the bigrams of one kana or Hangul word count as one term (ラーメン no longer outweighs 発祥);
  - a page with none of the question's names (capitalised words not at the start of a sentence: Токио, DSGVO; "US"
    and "United States" count for "USA", likewise "UK") is off-topic, however many generic words it shares;
  - a katakana word of 3+ characters counts as such a name. A page has it when one of its katakana words holds it
    (スカイツリータウン), or is a part of it holding most of it (サーバ for サーバー); not when a word only begins the same
    (ディズニーシー for ディズニーランド) or the bigrams come from different places (インデックスファンド for インド). A page
    may also spell it another way, always as a whole word: another katakana spelling (ウイルス / ウィルス, ヴァイオリン /
    バイオリン, ﾗｰﾒﾝ, with or without a final ー on long words; ビール is not ビル), the end of a compound for words of 4+
    letters (コロナウィルス for ウイルス; マインド is not インド), a listed abbreviation (スマホ / スマートフォン, パソコン,
    リモコン, エアコン, コンビニ, デジカメ, アプリ, ファミレス and fourteen more; no generic rule, which took
    スマイルホーム for スマホ), PC / TV (also full-width) for パソコン / テレビ, and hiragana or kanji forms from short lists
    (タバコ / たばこ / 煙草, タマネギ / 玉ねぎ, ジャガイモ / じゃが芋; emphasis katakana キレイ / きれい / 綺麗, オススメ / おすすめ),
    bounded so that いくら is not イクラ nor しょうがない ショウガ;
  - names in a question that reads as Polish match their case forms: one case ending is taken off both words and the
    stems must be equal (Krakowa ~ Krakowie, Kolumbii ~ Kolumbia, but not Kolumbem, Columbus), plus the locatives
    "-czech", "-szech", "-rzech" of plural names (w Niemczech ~ Niemcy, we Włoszech ~ Włochy), "-dze" (w Pradze ~
    Praga) and "-ce" (w Polsce ~ Polska, but not the adjective in "Polski Fiat"). A page's bare stem counts only for a
    name in "-sk" (Gdańska ~ Gdańsk), so Indiana is not Indian, Jacka not Jack, Mario not Maria; a genitive question
    against a page that has only "Kraków" is still a miss;
  - a name also matches its adjective or demonym (so "German minimum wage" is kept for "minimum wage in Germany"):
    the name, or the name without its final vowel or "y", plus a demonym ending (English -an, -ian, -ean, -ine, -ese,
    -ish; Spanish, Italian and Portuguese -ano/-ana, -eño, -eiro, -ol/-ola, -és/-esa; French -ais, -ois, -ien; German
    -isch; Scandinavian -isk), always a longer word (Mexico ~ Mexican, mexicanos; España ~ española, españoles; Brasil
    ~ brasileiro), the bare name without "-y" only for a name in "-y" (Germany ~ German) and "-e" only for a name in
    "-ina" (Argentina ~ Argentine); a name in "-o" takes no "-i…" ending (Colombo is not Colombian). Russian and
    Ukrainian names match their "-ский" / "-ський" adjective (России ~ российский, Китае ~ китайских, Україні ~
    українських), and a capitalised English demonym in the question matches the name (Ukrainian ~ Ukraine). Indiana is
    still not Indian, Colombia not Colombo, Romania not romance, Austria not Australian; Polish "-ski" adjectives stay
    out ("Krakowskie Przedmieście" is in Warsaw);
  - U+2010 and U+2011 in names read as "-" (Wi‑Fi = Wi-Fi).
- Offline research-relevance benchmark: `python -m fresh_web.bench` runs the real `web_research` pipeline with a
  fake search engine and reader on three sets of recorded pages labelled on/off-topic, with the passage that answers
  each question, and prints off-topic filter precision/recall, on-topic pages kept, golden recall@3, hit@1,
  per-language and per-hard-case tables and the time taken (`--set` picks one set, `-v` lists the misses, `--json`).
  The sets: the benchmark (44 questions in 14 languages, 143 pages; accent-less questions, "how does X work", CJK
  without spaces, Arabic articles, Turkish suffixes, acronyms, names made of common words), a held-out set written
  by reviewers (`bench/holdout`, 87 questions, 176 pages) and the reviewer probes (`bench/probes`, 74 questions with
  one page each: katakana spellings and near-misses, Polish case forms, country names and their adjectives,
  controls). All three were used while the rules were developed; none is an untouched test set. Precision / recall /
  on-topic kept / recall@3: benchmark 88.7 / 85.5 / 93.2 / 92.0 %, held-out 94.6 / 80.5 / 95.5 / 96.0 %, probes
  72.4 / 95.5 / 84.6 / 84.6 %, all three (205 questions) 88.5 / 84.1 / 92.1 / 91.8 %. A unit test fails when any
  number of any set drops below its floor (exactly one more miss than now).

### Changed
- `doctor` exits with code 1 and prints a `PROBLEMS` list when a search kind has no working primary backend, also
  when only a fallback answered (DuckDuckGo blocked, so `web` searches return Wikipedia articles alone).
- `robots.txt` that answers 5xx, or gives no answer within the full 8-second robots timeout, now means complete
  disallow for that origin, as RFC 9309 §2.3.1.4 asks, instead of allow; it is remembered in memory for 2 minutes
  only and the error says how long is left. 4xx still means allow all. A DNS, connection or TLS failure is reported
  as the page's own network error, with no robots advice, and is not remembered; a robots.txt timeout that only had
  the page's leftover budget is the page's timeout and is not remembered either (review #6: a slow first redirect hop
  used to lock the next origin out for 10 minutes).
- `web_read` output: the first line is the requested `URL:`; title, author, site and `Redirected to:` are the first
  lines inside the envelope.
- `FRESH_WEB_USER_AGENT` is documented as not changing `robots.txt` matching, which always uses the `fresh-web` token.
- CI starts each launcher with an MCP `initialize` request.

### Security
- Hidden-text ("ASCII smuggling") filter extended: Hangul filler letters (U+115F, U+1160, U+3164, U+FFA0), the combining grapheme joiner (U+034F) and Khmer inherent vowels (U+17B4/5) are removed with the other invisible characters (all format characters, tag characters, variation-selector smuggling and bidi controls were already). A ZWJ/ZWNJ is kept only between two ordinary non-ASCII characters (Persian, Indic scripts, emoji), never next to another joiner or format character. When characters of the hiding kind were removed, `web_read` adds a visible note "[hidden characters removed]". Linear time on 4 MB input; CJK, Arabic, Hindi and emoji are untouched.
- On POSIX the cache directory and its namespace directories must belong to the current user and not be writable by group or others (a directory of ours with loose bits is tightened to 0700; anything else is refused, the per-user default is used and `doctor` says so). Entries are deleted through a descriptor of the namespace directory opened with `O_NOFOLLOW | O_DIRECTORY` (`unlink(dir_fd=)`), or after a fresh `lstat` where that is unavailable, so a namespace swapped for a symlink cannot redirect a deletion.
- The disk cache only touches files it created. Pruning and `clear-cache` used to glob every `*.json` under `FRESH_WEB_CACHE_DIR`, so pointing it at a project or home folder (e.g. via a cloned repo's settings) could delete the user's own files. Now only `<dir>/<namespace>/<40 hex>.json` is ever pruned or cleared; a `.fresh-web-cache` marker is written into an empty or new directory; a non-empty directory without the marker is refused (the per-user default is used and `doctor` says so); symlinks and junctions are never followed.
- Review #15: PDF literal strings are scanned by counting parentheses instead of a backtracking regex: a string that never closes and is full of `\(` no longer makes tokenizing quadratic while holding the GIL (a 631-byte PDF froze the server for ~2 minutes; now 0.01 s), and a 4 MB string needs ~26 MB instead of ~0.9 GB. Strings may now nest to any depth.
  Plain strings (no escapes, no nested parentheses) are still matched by the regex engine in one step, so the hand
  scan costs nothing on ordinary PDFs (RFC 9110: 1.7 s → 1.26 s, as before the change); escapes are decoded by one
  regex pass instead of a Python loop over every byte (a 4 MB string with one escape: 0.22 s → under 0.01 s).
- Review #6: a crafted PDF object stream can no longer exhaust memory. Each `/ObjStm` index entry was copied up to
  256 KiB in advance, so a 34 KB file whose index pointed every entry at the same region allocated about 1.7 GB
  (5 GB for a 0.1 MB file). Entries are now kept as offsets and sliced when read, capped by `/N` and 100,000 in all,
  counted against the 16 MB decompression budget, and the loop checks the deadline: peak memory about 2 MB
  (11 MB for 40,000 entries).
- Review #4: removing junk elements is linear (a page of 200k `<input>` siblings took seconds and grew quadratically; 5 MB of `<header>` siblings ran past 90 s); end tags and implicit closes no longer scan the open-element stack when the tag is not open (stray end tags on a deep page: 8.6 s → 1.8 s); feed items nested inside items are not re-read and each feed field is capped (4.5 MB nested titles: 33 s and a 900 M-character result → instant, 300 chars).
- Hostile input can no longer stall the server (CPU work runs under the GIL and blocked every other tool call):
  broken-feed parsing, multi-member gzip decoding and HTML extraction are now linear in the input size
  (crafted 160 KB feed: 25 s → 0.02 s; 5 MB of empty gzip members: 157 s → instant, at most 1000 members and
  bounded by the fetch deadline; 4.8 MB of nested lists: 84 s → under 10 s). Lists nested deeper than seven levels
  keep the seventh level's indentation.
- The connect timeout covers all of a host's addresses together (at most six are tried), instead of applying to each:
  a name with 20 dead addresses took 20 × the timeout.
- Entity declarations anywhere in a feed (not only in the first 20 KB) keep it away from expat; feed links lose
  invisible and bidi characters; `fec0::/10` (site-local IPv6) is blocked.
- `web_research`: URLs and server errors of sources that could not be read are printed inside the envelope.
- HTML rendering is linear for nested tables and definition lists: each cell and term is rendered once (nested tables
  of depth 20: 4.8 s → under 0.01 s, depth 30 would have taken hours; nested `<dl>` of depth 20: 5.7 s and 34 MB of
  output → under 0.01 s and 0.4 KB). A global render budget (nodes visited, characters produced across nesting levels)
  backs this up for any future construct: when it runs out the text is cut short with a note. Blockquote markers stop
  at six levels, like list indentation.
- The HTML parser joins text split into many pieces (stray end tags, comments, tags past the node cap) once instead
  of re-copying it per piece: 5 MB of `x</q>` took 25 s, now 2 s.
- Invisible, bidi and tag characters can no longer reach the agent through search results: every `SearchResult`
  field is cleaned and kept on one line when created (feed `<source>` names, Brave hostnames, Wikipedia titles, HN
  ids were not), backend failure reasons are cleaned, and `envelope()` cleans its body and source again.
- Failed fetches print only the requested URL's host outside the envelope; the error details, which can name a
  redirect target or quote the server, go inside it and are flagged.
- `web_read` flags instruction-like lines in the returned slice only, judging cut lines whole, instead of scanning
  the whole page on every call and pagination step (a 5.5 MB adversarial line cost about 5 s per call).
- JSON-RPC batches are rejected for protocol 2025-06-18 and later (MCP removed them); for older revisions a batch
  containing tool calls runs on the worker pool instead of blocking the input thread.
- More angle-bracket look-alikes (U+1438/U+1433, U+276C/D, U+29FC/D, U+300A/B, U+227A/B) count as fake envelope tags.

### Fixed
- The shell fingerprint of the fetched page and the asset set of the rendered DOM are read by one tokenizer, so comments and raw text (`<noscript>` ...) count for neither: a shell with only inline scripts and a `<noscript><link href=...>` is no longer taken for a different page.
- A cache from before markers that is accepted gets its marker at once, so `clear-cache` and pruning manage it before the server writes.
- If only the memory limit / completion port of the Windows job object fails, the browser gets a plain kill-on-close job (retry) before the fallback to `taskkill`.
- Review #23: in "how does X work" questions (how/wie/cómo/comment/come/jak/как/як/nasıl) the work verb is not a required topic term, so a page about X is not skipped for lacking "works"/"funktioniert" ("Wie funktioniert die Wärmepumpe?" skipped the heat-pump article).
- Review #21: marking never-closing parentheses iterates the scan's arrays directly instead of copying them into lists (a 4 MB stream of "(" peaked at 268 MB, now 105 MB).
- Review #20: a failed string scan also remembers the escaped "(" that never close, so a name ending in a backslash ("/x\(") cannot make later strings fail again; the failed-scan budget that then turned real strings into stray bytes is gone (the deadline inside the scan still bounds the time).
- Review #19: a "(" without a matching ")" is found in one stack pass and remembered in a bitmap, so it is skipped in O(1) later; no byte budget cuts the stream any more (two "(smile :-( ok)" near the top of a 780 KB page dropped everything after them). The string scan checks the time budget itself, so one string cannot hold it, and text cut by the deadline is flagged as truncated.
- Review #18: once no inline-image end (EI) is found after an ID, later IDs in the stream do not search again (that was quadratic: a 4 KB PDF of repeated "ID" took ~90 s).
- Review #17: an inline image ends at "EI" after whitespace or ">" (ASCIIHex/ASCII85 data) or before a NUL; when no end is found, reading goes on instead of stopping; the failed-scan budget is one stream length.
- Review #16: inline-image data (BI … ID … EI) is skipped and content-stream comments are dropped, so a stray parenthesis or bracket in them no longer swallows the page text that follows (lost in up to half of simulated Ghostscript pages before, none now); a "(" that never closes is a stray byte and reading goes on, with failed scans sharing a linear budget.
- PDF `/ActualText` is honoured: the text a producer attaches to a marked-content span (`/Span <</ActualText (fi)>>
  BDC … EMC`) replaces the glyphs inside it, so ligatures, symbols and glyphs without a `/ToUnicode` entry read
  correctly.
- Review #14: PDF words and lines follow where the text is drawn, not the operators that move it. A move along the
  line is a word space only when it leaves a gap of more than 0.18 em after the glyphs already drawn, measured with
  the font's real widths (`/Widths` and `/FirstChar`, Type3 `/FontMatrix`, CIDFont `/W` and `/DW`; the Tf size, text
  matrix and CTM, `Tc`, `Tw`, `Tz` and `Ts`); a line break needs the baseline to move by more than half an em, so `ET`
  and `Tm` on the same line no longer break it. Chrome-printed pages (one `Td` per glyph) read "Python" and "Guido van
  Rossum" instead of "P y t h o n" (single-letter words on the Wikipedia "Python" PDF: 39% → 2%); Word exports read
  "information from" and "case-patients" instead of "informatio" / "n from"; Japanese keeps "2024年１月" whole (a gap
  next to a Chinese or Japanese character must exceed an em). A raised or lowered run (footnote mark) stays a word of
  its own. A text object split across a page's `/Contents` streams is no longer dropped (whole tables and paragraphs
  come back in the Japanese population report and the Russian UDHR). `/W` entries are capped per font (65,536) and per
  document (262,144), a width array shared by many fonts is parsed once, and a 400-digit number in `/W` no longer
  raises.
- Review #14: Type0 strings are read as separate two-byte codes (a glyph number in D800–DBFF no longer merges with the
  next one into one character); a `/ToUnicode` destination that is a tab, CR or LF reads as a space; an oversized
  `bfrange` is skipped without dropping the CMap entries after it.
- Review #13: PDF pages are no longer dropped silently after 3,000 streams. Only streams that can draw page text
  count against that cap (RFC 9110's 3,500 empty link appearances, fonts, images and object streams do not), a page's
  content past the scan is found from its object offset, and a "PDF truncated" note says when a size or time limit
  did cut the text (RFC 9110 now starts at the Abstract, not at §2.4).
- Review #13: PDF fonts honour `/Encoding /WinAnsiEncoding` and `/MacRomanEncoding` (named or as `/BaseEncoding`), and
  codes 0x80-0x9F that no font maps decode as cp1252: the IRS W-4 reads "Employee’s" and "Steps 2–4" again instead
  of "Employees" and "Steps 24".
- Review #13: Type0 (Identity-H) PDF fonts decode their two-byte codes through the `/ToUnicode` CMap: ligatures in
  RFC 9110/9114, and RFC 9293 and 9562, which could not be decoded before. Glyph numbers a CMap does not map are
  dropped rather than read as Latin-1; CMap codes are capped per CMap (16,384) and per document (262,144).
- Review #13: a date inside a sentence at the top of a page ("The report, published on 3 May 2019, …") no longer
  stops the footer's "Last updated: November 10, 2026" from being read; `date_from_url` reads `/2025/20250809`
  (Debian News).
- Review #12: a bare "Released Oct 8, 2024" heading a block dates the page again (OpenBSD, Apple security pages), and a footer label is read only when the page head has no date.
- Review #11: an English question with one accented foreign function word is no longer routed to another
  language ("What is the population of São Paulo?", "Who composed Für Elise", "Deutschland über alles" stay English
  and search en.wikipedia.org): a language's letters count only outside its own function words; "são" is an
  ambiguous Portuguese word, so "São Paulo" keeps both terms.
- Review #11: "released" and "posted" count as visible date labels only as labels: "The iPhone 16 was released on
  September 20, 2024" in an article no longer becomes its published date (the footer "Posted on November 10, 2026"
  does). A label with ":" beats one starting a block or after a byline separator, which beats one inside a sentence.
  A bare "Release date July 16, 2010" (film or product infobox) is the subject's date, not the page's, and is ignored;
  "Release Date: Feb. 4, 2025" still counts.
- Review #11: `doctor` runs its searches with the cache bypassed: a result cached while a backend worked hid that it
  was down (and an old failure that it was back).
- Review #11: Hacker News `optionalWords` are only stopwords and question words: "C" in "C vs Rust" and "7" in
  "Windows 7 end of life" stay required.
- Review #10: research folds letters that have no Unicode decomposition (ł ø đ ð æ œ ħ ı þ, so "Lodz", "Wroclaw" and
  "Tromso" match "Łódź", "Wrocław" and "Tromsø"), Vietnamese ("Ha Noi" ~ "Hà Nội"), Greek accents and ligatures;
  Cyrillic ё matches е; text is NFC-composed first (decomposed "Jürgen") and Turkish İ lowers to a plain i, so
  "İstanbul" no longer splits at the combining dot. Turkish and Polish question and function words are recognised
  (also typed without diacritics), and a Turkish suffix after an apostrophe is dropped ("İstanbul'un", "Ankara'nın").
- Review #10: Hacker News search sends the query's stopwords and question words as Algolia `optionalWords`: Algolia
  requires every query word, so "What is the latest Rust release?" matched almost nothing.
- Review #10: Wikipedia searches the edition of the language a Latin-script question reads as (French, Spanish,
  Portuguese, German, Italian, Turkish, Polish: "¿Cuál es la capital de Australia?" goes to es.wikipedia.org); the
  configured edition otherwise.
- Review #10: the visible-date fallback reads "Release Date: Feb. 4, 2025" (python.org), "Published on …" and
  "Date published:" labels as the published date and no longer glues adjacent blocks together; DuckDuckGo reports
  the same error from both endpoints once.
- Review #9: research matches across diacritics ("cual es la poblacion de madrid" now finds "Población de Madrid"; ß→ss), Arabic words are normalised (article and prefixes, alif/ta marbuta/alif maqsura forms), Italian question and function words are recognised, accents plus two ambiguous words mark a language, Russian/Ukrainian "стоит/коштує" are question words.
- Review #8: foreign function words that are also English words are dropped from the question only, never from pages (short questions such as "Que es Kubernetes" or "Comment fonctionne la photosynthèse ?" were losing their sources); "tem", "dem", "foi", "ont", "ser", "elle", "ces" are no longer always dropped (TEM, DEM, FOI, ONT, CES); an unfiltered /ToUnicode stream is capped like a compressed one (a 20 MB PDF: 14 s → 0.5 s).
- Review #7: `web_research` handles apostrophes: `Python's` had become `python'` (edge trim, then the plural rule)
  and matched nothing, so "Python's GIL removal status" skipped every source. Typographic apostrophes are normalised,
  a trailing `'s` or `'` is dropped before the plural rule, and French/Italian elided articles are stripped
  (`l'Australie` ~ `l’Australie`, `qu'est-ce`, `dell'Italia`).
- Review #7: foreign stopwords that are also English words (`comment`, `pour`, `actual`, `os`, `em`, `la`, `des`,
  `est`, `com`, `aux`, `con`, `von`, `et`, German `hat`/`die`/`war`/`mit`...) are dropped only when the text reads as
  that language (two of its unambiguous function words, one plus its accented letters or two ambiguous ones, or
  `¿`/`¡`): "YAML comment syntax", "best OS for programming", "LA weather forecast" and "em vs rem CSS" keep them.
  More question words are stopwords: German `viele`/`viel` ("Wie viele Einwohner hat Berlin?" keeps only
  `einwohner`, `berlin`), Spanish `tiene`/`tienen` and unaccented `cuantos`, Spanish `hay` (Spanish text only),
  French `est-ce`/`a-t-il`, Portuguese `tem`/`têm`/`há`, Russian/Ukrainian `что такое`/`що таке`, `має`, `як`, `де`.
- Review #7: Russian/Ukrainian stem matching is tighter: two letters are cut only from words of six or more letters,
  one from shorter ones, and at most three may follow (one for four-letter words): `страна` no longer matches
  `страница`, `рубля` `рубрики`, `токио` `токены`; `население` ~ `населения` and `цена` ~ `цены` still match.
- Review #7: the Wikipedia fallback searches the edition of the query's script (Cyrillic → `ru`, or `uk` with
  `і ї є ґ`; kana → `ja`, Han → `zh`, Hangul → `ko`, Arabic → `ar` or `fa`, Hebrew, Greek, Devanagari, Thai) instead
  of always `FRESH_WEB_WIKI_LANG`, which still applies to Latin-script queries and to its own script.
- Review #7: PDF text keeps TeX ligatures and special glyphs: each page's fonts are resolved and the current font is
  tracked, so codes a font's `/Encoding /Differences` maps to known glyph names (`fi`, `fl`, `ffi`, `Lslash`,
  `dotlessi`, `quoteright`, `endash`, `uniXXXX`...) and its `/ToUnicode` CMap are applied (arXiv 1706.03762:
  `signi\x02cantly` → `significantly`, `Łukasz Kaiser`). Without an `/Info` title the first page's largest upright
  text is used when it stands out and is at most 200 characters ("Attention Is All You Need", not "1706.03762").
- Review #6: highlighted code keeps its comments: inside `<pre>`/`<code>` the class names `token comment` and
  `hljs-comment` are syntax tokens, not page comments, and brackets there are code (`x = load(# inline)` had become
  `x = load`; Docusaurus code lost its `// ...` lines).
- Review #6: `web_research` no longer drops good sources as off-topic for questions in other languages: hiragana-only
  bigrams (particles bridged together, `はど`, `のく`) and `…を教えてください` are not key terms; question and function
  words in Russian, Ukrainian, German, Spanish, French, Portuguese and Arabic are stopwords (`какова`, `cuál`,
  `welche`, `ما`); Russian and Ukrainian words match on a shared stem (`населения` ~ `население`).
- PDF `/Info` dates written in ISO form (`D:2023-01-01`) are read as dates instead of a `-01:00` offset; impossible
  fields (month 13) give no date.
- The TLS missing-issuer hint also names the other usual cause: this computer's trust store lacks the root
  certificate (common on Windows, which installs roots on demand).
- Review #5: `web_research` reads Chinese, Japanese and Korean questions again. Text without spaces was one huge
  "word", so "東京の人口は何人ですか" or "北京的人口是多少" skipped every source as off-topic; CJK runs are now split
  into character bigrams (plus single Han characters) for questions and passages alike, CJK function words and
  question words are dropped, Korean particles are stripped, and topic coverage ignores characters already inside
  one of the question's bigrams.
- PDF text follows the page tree (`/Root` → `/Pages` → `/Kids` → `/Contents`, including objects packed in `/ObjStm`
  streams and indirect `/Contents` arrays) instead of file order: arXiv 1706.03762 put its title 36,000 characters
  in. When the tree cannot be followed the text stays in file order and a note says so. The PDF's `/Info` title and
  creation/modification dates are used; a title taken from the file name no longer includes the query string.
- The feed channel title is decoded like item titles (`Tom &amp; Jerry&#39;s` was shown as is).
- HTML: a definition term that already ends in `:` or `：` gets no second colon and empty terms are dropped; brackets
  emptied by junk removal are dropped too (LWN headlines began with `[]`); a list item holding only a nested list no
  longer prints `- - item`; adjacent links get a space between them.
- A TLS certificate failure names the reason, and when the issuer is missing explains that the server's certificate
  chain is probably incomplete (browsers repair that themselves, Python does not).
- Dates outside the representable range (`0001-01-01T00:00:00+05:00`, `Last-Modified: … 9999 … -0500`) are ignored instead of failing `web_read`, a search backend or a research source with an internal error; definition lists keep content that is not in a `dt`/`dd` (a `<p>` or loose text, content flattened past the depth cap); `max_chars: 1e400` or `"inf"` is an input error, not an internal one.
- Layout tables keep their links (cells were rendered twice and link de-duplication dropped them the second time),
  and text sitting directly inside a `<table>` (or past the parser's nesting cap) is no longer lost.
- A UTF-16/32 label in `<meta charset>` or `<?xml encoding?>` without a byte-order mark decodes as UTF-8 (WHATWG),
  and a UTF-16/32 `Content-Type` label on bytes without NULs is ignored: such pages were decoded as CJK garbage.
- The injection heuristic for "ignore ..." needs an instruction noun (instructions, prompt, directives), or a
  backward-pointing qualifier for rules/context/messages: ordinary prose such as "You can generally ignore the
  messages about skipped tests" (CPython's README) is no longer flagged.
- `robots.txt` with a UTF-8 byte-order mark is honoured; the first research passage of a source also respects the
  per-source budget.
- Hard per-fetch deadline: a watchdog shuts the socket down at `FRESH_WEB_TIMEOUT`, so a server that trickles bytes
  (slow-loris) can no longer hang `web_read` or keep research and search threads busy.
- Page-controlled metadata (title, author, site, redirect target, titles of skipped and unread results) is printed
  inside the `<untrusted-web-content>` envelope and flagged; printed URLs are percent-encoded; a folded `Location`
  header can no longer inject text.
- Look-alike fake envelope tags (U+2010 hyphens, fullwidth brackets, combining marks, Cyrillic/Greek letters) are removed.
- Crafted PDFs can no longer freeze the server: stream scanning is linear and each document has a time budget.
- The launchers run Python from the plugin folder, so modules in the caller's working directory are never imported;
  the Windows launcher enforces Python 3.9+ for `py -3` too.
- API keys, tokens and cookies are dropped when a redirect leaves the original origin (including https to http), and
  request bodies are never resent to another origin.
- `bin/fresh-web` is executable in git (it was 100644, so the plugin failed to start on Linux and macOS with EACCES).
- The HTTP `Last-Modified` header is no longer reported as the article's modified date; a date in the URL path is
  used when the page has none, and the header is shown separately as "server Last-Modified".
- `robots.txt` matching follows RFC 9309 (wildcards, `$`, longest match, Allow wins ties) on every Python version.
- `web_research` replaces off-topic sources with spare candidates instead of returning fewer sources.
- Deeply nested JSON (pages, JSON-LD, API responses, JSON-RPC lines) no longer raises `RecursionError`.
- Multi-member gzip bodies are decoded completely.
- Cancellations of finished or unknown requests are no longer kept in memory.
- `web_read` with `start` past the end says so.

## [0.1.0] - 2026-11-21

First public release.

### Added
- Stdio MCP server in pure Python standard library (3.9+), no API keys, no telemetry.
- `web_search` tool: kinds `web`, `news`, `tech`; freshness `day`/`week`/`month`/`year`; dated, de-duplicated,
  freshness-aware ranking across DuckDuckGo, Bing News, Google News, Hacker News and Wikipedia.
- `web_read` tool: clean Markdown from HTML, RSS/Atom, JSON, plain text and simple PDFs, with published/modified dates
  and pagination (`start`).
- `web_research` tool: search, parallel reads and verbatim passages with `[n]` citations; off-topic sources are skipped.
- Optional backends: Brave Search API, Tavily API and self-hosted SearXNG.
- Untrusted-content envelope, invisible-character stripping and prompt-injection line flagging.
- SSRF guard (resolve once, public addresses only), per-hop redirect validation, response and decompression size caps.
- `robots.txt` support, per-host rate limiting, on-disk cache with TTLs and size bound.
- Command line: `search`, `read`, `research`, `doctor`, `clear-cache`.
- Claude Code plugin packaging: manifest, MCP launchers (`bin/fresh-web`, `bin/fresh-web.cmd`) and the `fresh-web` skill.
- 138 unit tests (no network required) and a GitHub Actions workflow for Linux, macOS and Windows on Python 3.9 and 3.13.

[Unreleased]: https://github.com/Vobank/fresh-web/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/Vobank/fresh-web/releases/tag/v0.1.0
