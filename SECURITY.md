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
| **Prompt injection through pages, snippets, feeds, PDFs** | All fetched text is wrapped in `<untrusted-web-content id="<random>" source="...">` with a random per-call id in the closing tag, so a page cannot forge the end of the envelope; forged envelope tags in the content are replaced. Invisible characters used to hide text (zero-width, bidi overrides, Unicode tag characters, variation-selector smuggling, control characters) are stripped. Lines matching instruction-like heuristics are prefixed with a visible marker and a warning is added to the output. The bundled skill tells the model to treat the content as data. | `fresh_web/sanitize.py`, `fresh_web/tools.py`, `skills/fresh-web/SKILL.md` |
| **SSRF / private network access** (localhost, LAN, cloud metadata, DNS rebinding, numeric and IPv6-embedded address tricks) | Only `http`/`https`; URLs with embedded credentials are rejected. The host is resolved once, every resolved address must be globally routable (loopback, private, link-local, multicast, reserved, carrier-grade NAT, IPv4 embedded in IPv6 including mapped/6to4/Teredo/NAT64 are refused), and the socket connects to that exact validated address, so there is no check-then-resolve gap. Local names (`localhost`, `.local`, `.internal`, `.home.arpa`) are refused up front. If any address of a name is non-public the request is refused. Off-switch: `FRESH_WEB_ALLOW_PRIVATE=1`. | `fresh_web/netguard.py`, `fresh_web/fetcher.py` |
| **Redirects to internal targets** | Redirects are followed manually; every hop is re-validated (scheme, credentials, resolution, robots) and the number of hops is capped (`FRESH_WEB_MAX_REDIRECTS`, default 5). | `fresh_web/fetcher.py` |
| **Oversized or hostile responses** (huge bodies, compression bombs, slow-loris, entity bombs) | Body read is capped (`FRESH_WEB_MAX_BYTES`, default 5 MB, compressed and decompressed); an overall per-request deadline (`FRESH_WEB_TIMEOUT`) bounds slow servers; truncation is reported in the output. Feed parsing has a tested entity-expansion fixture. Search backends run under a hard deadline so one slow engine cannot stall a call. | `fresh_web/fetcher.py`, `fresh_web/feeds.py`, `fresh_web/search/engine.py` |
| **Abuse of third-party sites** | `robots.txt` is checked per origin and per redirect hop (cached six hours); per-host rate limiting (`FRESH_WEB_HOST_INTERVAL`, default 1 s); bounded parallelism in research. | `fresh_web/robots.py`, `fresh_web/ratelimit.py`, `fresh_web/research.py` |
| **Cache poisoning / tampering** | The cache stores raw parsed content, never sanitized output or envelopes: sanitization, flagging and enveloping run on every response, including cache hits, so a poisoned entry cannot bypass them. Entries are keyed by SHA-256 and verified against the stored key; reads fail soft (a corrupt entry is a miss); writes are atomic; size is bounded and entries expire (TTLs configurable). Error and binary responses are not cached. The cache directory is per-user; anyone who can write to it can already run code as that user. | `fresh_web/cache.py`, `fresh_web/reader.py` |
| **Secret leakage** | No telemetry. Optional API keys are read from the environment and sent only to their own API host (Brave, Tavily). The default User-Agent carries no user data. | `fresh_web/config.py`, `fresh_web/search/keyed.py` |

## Known limits (read before relying on it)

- Injection flagging is heuristic. It will miss novel phrasing and may flag harmless text. It is a speed bump and a
  signal to the model, not a guarantee. The envelope and the model's own judgment remain essential. Never give the
  model privileges you would not give to the web pages it reads.
- The guard protects fetches made by fresh-web. It does not sandbox the MCP client or other tools.
- With `FRESH_WEB_ALLOW_PRIVATE=1` the SSRF protection is off for page reads. A SearXNG URL you configure is contacted even if it is private, by design.
- `robots.txt` handling is a courtesy and an ethics feature, not a security boundary.
- Search results come from scraped third-party services; their content is untrusted in the same way as pages.

## Verification

The test suite (`python -m unittest discover -s tests -t .`) covers address classification and numeric obfuscations
(`tests/test_netguard.py`), fetcher limits and redirects against local servers (`tests/test_fetcher.py`), sanitization
and injection flagging (`tests/test_sanitize.py`), and robots/cache behavior (`tests/test_feeds_cache_robots.py`).
