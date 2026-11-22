# Security policy

## Reporting a vulnerability

Please report security issues privately through GitHub: open the repository's **Security** tab and choose
**Report a vulnerability** (private security advisory) at https://github.com/Vobank/fresh-web/security/advisories/new.
Do not open a public issue for an exploitable bug. Include the version (`python -m fresh_web --version`), the
tool call or URL involved and, if possible, a minimal reproduction. Expect an acknowledgement within a few days.
Only the latest release is supported.

## What fresh-web does with untrusted input

fresh-web fetches arbitrary web pages on behalf of a language model. Every byte of a page, a search snippet or a
redirect is controlled by someone other than the user. The server runs locally with the user's privileges and network
position, so the main risks are the model being steered by page text and the server being used to reach internal resources.

## Threat model and defenses

| Threat | Defense | Where |
|---|---|---|
| **Prompt injection through pages, snippets, feeds, PDFs** | All fetched text is wrapped in `<untrusted-web-content id="<random>" source="...">` with a random per-call id in the closing tag, so a page cannot forge the end of the envelope. Page-controlled metadata (title, author, site name, redirect target, titles of skipped or unread results) goes inside an envelope too and is flagged like the text, and so do the details of a failed fetch (they can name redirect targets and quote the server); only fresh-web's own lines (requested URL and its host, parsed dates, fetch notes) are outside. Every search result field (title, URL, snippet, source, extra links) is cleaned and kept on one line when the result is created, for every backend, and `envelope()` cleans its body and source again as defence in depth. Printed URLs are percent-encoded (whitespace, controls, invisible characters, quotes, angle brackets), and a folded `Location` header cannot add text. Forged envelope tags in the content are replaced, including look-alikes (dash and space variants, fullwidth, CJK, Canadian-syllabics and other angle-bracket look-alikes, combining marks, common Cyrillic/Greek look-alike letters). Invisible characters used to hide text (zero-width, bidi overrides, Unicode tag characters, variation-selector smuggling, control characters) are stripped. Lines matching instruction-like heuristics are prefixed with a visible marker and a warning is added to the output. The bundled skill tells the model to treat the content as data. | `fresh_web/sanitize.py`, `fresh_web/tools.py`, `skills/fresh-web/SKILL.md` |
| **SSRF / private network access** (localhost, LAN, cloud metadata, DNS rebinding, numeric and IPv6-embedded address tricks) | Only `http`/`https`; URLs with embedded credentials are rejected. The host is resolved once, every resolved address must be globally routable (loopback, private, link-local, multicast, reserved, carrier-grade NAT, IPv4 embedded in IPv6 including mapped/6to4/Teredo/NAT64 are refused), and the socket connects to that exact validated address, so there is no check-then-resolve gap. Local names (`localhost`, `.local`, `.internal`, `.home.arpa`) are refused up front. If any address of a name is non-public the request is refused. Off-switch: `FRESH_WEB_ALLOW_PRIVATE=1`. | `fresh_web/netguard.py`, `fresh_web/fetcher.py` |
| **Redirects to internal targets** | Redirects are followed manually; every hop is re-validated (scheme, credentials, resolution, robots) and the number of hops is capped (`FRESH_WEB_MAX_REDIRECTS`, default 5). | `fresh_web/fetcher.py` |
| **Credentials or request bodies leaking through redirects** | When a redirect leaves the original origin (scheme, host or port, so also https to http), `Authorization`, `X-Subscription-Token`, `Cookie` and similar headers are dropped, and a request body is never resent: a 307/308 to another origin fails instead. | `fresh_web/fetcher.py` |
| **Code planted in the working directory** (a cloned repository with `fresh_web/__main__.py` or `json.py`) | `python -m` imports from the current directory first, so both launchers change to the plugin folder before starting Python; the Windows launcher also enforces Python 3.9+ for `py -3`. | `bin/fresh-web`, `bin/fresh-web.cmd` |
| **Oversized or hostile responses** (huge bodies, compression bombs, slow-loris, entity bombs, parser bombs) | Body read is capped (`FRESH_WEB_MAX_BYTES`, default 5 MB, compressed and decompressed); truncation is reported in the output. A watchdog enforces a hard per-fetch deadline (`FRESH_WEB_TIMEOUT`): it shuts the socket down even if the server keeps trickling header or body bytes, and the fetch fails with a timeout. PDF parsing scans linearly with a time budget per document, and objects packed in `/ObjStm` streams are indexed lazily (at most 100,000 entries, one 16 MB decompression budget), so an index that points every entry at the same region cannot multiply memory; deeply nested JSON falls back to plain text. HTML parsing and rendering are linear in the input (each table cell and definition-list term is rendered once, nesting-dependent indentation is capped), with a global render budget (nodes visited, characters produced) as a backstop that cuts the text short with a note. Injection flagging in `web_read` scans only the slice each call returns. In protocol revisions that still allow JSON-RPC batches, a batch with tool calls runs on the worker pool, not the input thread. Feed parsing has a tested entity-expansion fixture. Search backends run under a hard deadline so one slow engine cannot stall a call. | `fresh_web/fetcher.py`, `fresh_web/pdf.py`, `fresh_web/reader.py`, `fresh_web/feeds.py`, `fresh_web/search/engine.py` |
| **Abuse of third-party sites** | `robots.txt` is checked per origin and per redirect hop (cached six hours; a 5xx answer or no answer within the full 8-second robots timeout counts as complete disallow, as RFC 9309 asks, remembered in memory for two minutes only; a DNS, connection or TLS failure is reported as the page's own error and not remembered, and a robots timeout cut short by the page's remaining budget is the page's timeout) with RFC 9309 matching implemented in fresh-web, so every supported Python version behaves the same; per-host rate limiting (`FRESH_WEB_HOST_INTERVAL`, default 1 s); bounded parallelism in research. | `fresh_web/robots.py`, `fresh_web/ratelimit.py`, `fresh_web/research.py` |
| **Cache poisoning / tampering** | The cache stores raw parsed content, never sanitized output or envelopes: sanitization, flagging and enveloping run on every response, including cache hits, so a poisoned entry cannot bypass them. Entries are keyed by SHA-256 and verified against the stored key; reads fail soft (a corrupt entry is a miss); writes are atomic; size is bounded and entries expire (TTLs configurable). Error and binary responses are not cached. The cache directory is per-user; anyone who can write to it can already run code as that user. | `fresh_web/cache.py`, `fresh_web/reader.py` |
| **Secret leakage** | No telemetry. Optional API keys are read from the environment and sent only to their own API host (Brave, Tavily); they are never forwarded when a redirect leads to another origin, and the Tavily POST body is never resent there. The default User-Agent carries no user data. | `fresh_web/config.py`, `fresh_web/search/keyed.py`, `fresh_web/fetcher.py` |

## Known limits (read before relying on it)

- Injection flagging is heuristic. It will miss novel phrasing and may flag harmless text. It is a speed bump and a
  signal to the model, not a guarantee. The envelope and the model's own judgment remain essential. Never give the
  model privileges you would not give to the web pages it reads. Patterns aim at text addressed to an AI ("ignore
  previous instructions"), so ordinary prose such as "ignore the messages about skipped tests" is not flagged.
- Look-alike detection for fake envelope tags covers common confusables, not every Unicode homoglyph; the random
  id in the closing tag is what actually ends an envelope.
- The fetch deadline covers connecting, TLS, headers and body, but not the operating system's DNS lookup, which
  cannot be interrupted from Python.
- The guard protects fetches made by fresh-web. It does not sandbox the MCP client or other tools.
- With `FRESH_WEB_ALLOW_PRIVATE=1` the SSRF protection is off for page reads. A SearXNG URL you configure is contacted even if it is private, by design.
- `robots.txt` handling is a courtesy and an ethics feature, not a security boundary.
- Search results come from scraped third-party services; their content is untrusted in the same way as pages.

## Verification

The test suite (`python -m unittest discover -s tests -t .`) covers address classification and numeric obfuscations
(`tests/test_netguard.py`), fetcher limits, slow-loris deadlines, redirects and credential stripping against local
servers (`tests/test_fetcher.py`), sanitization, look-alike envelope tags and injection flagging
(`tests/test_sanitize.py`), what is printed outside the envelope (`tests/test_research_tools.py`), hostile PDFs and
JSON (`tests/test_reader.py`), robots/cache behavior (`tests/test_feeds_cache_robots.py`), the launchers' executable
bit and working-directory isolation (`tests/test_launchers.py`), the JSON-RPC server (`tests/test_server.py`) and
hostile inputs that once cost super-linear time or smuggled text past the guards, with timing bounds
(`tests/test_hostile_input.py`).
