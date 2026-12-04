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
| **Prompt injection through pages, snippets, feeds, PDFs** | All fetched text is wrapped in `<untrusted-web-content id="<random>" source="...">` with a random per-call id in the closing tag, so a page cannot forge the end of the envelope. Page-controlled metadata (title, author, site name, redirect target, titles of skipped or unread results) goes inside an envelope too and is flagged like the text, and so do the details of a failed fetch (they can name redirect targets and quote the server); only fresh-web's own lines (requested URL and its host, parsed dates, fetch notes) are outside. Every search result field (title, URL, snippet, source, extra links) is cleaned and kept on one line when the result is created, for every backend, and `envelope()` cleans its body and source again as defence in depth. Printed URLs are percent-encoded (whitespace, controls, invisible characters, quotes, angle brackets), and a folded `Location` header cannot add text. Forged envelope tags in the content are replaced, including look-alikes (dash and space variants, fullwidth, CJK, Canadian-syllabics and other angle-bracket look-alikes, combining marks, common Cyrillic/Greek look-alike letters). Invisible characters used to hide text (all Unicode format characters: zero-width, bidi overrides, word joiners, tag characters; variation-selector smuggling; Hangul fillers, combining grapheme joiner; control characters) are stripped, judged on the output being built (never on the original neighbours), at most one joiner survives between two ordinary non-ASCII characters (Persian, Indic, emoji; a U+FE0F after an emoji symbol may precede it), a variation selector survives only directly after an ordinary character (one per character), and a "[hidden characters removed]" note counts every stripped format character (soft hyphen and LRM/RLM excepted). Text hidden by markup (attributes, inline styles, simple `<style>` rules: `.class`, `#id`, `tag.class`, display/visibility/zero font size/off-screen offsets/scale(0)/opacity 0/clip/zero-height overflow/same text and background colour, screen-reader-only classes) is dropped and a "[hidden page text removed: N chars]" note is added; at-rules (media queries), complex selectors and scripts are not evaluated. Lines matching instruction-like heuristics are prefixed with a visible marker and a warning is added to the output. The bundled skill tells the model to treat the content as data. | `fresh_web/sanitize.py`, `fresh_web/tools.py`, `skills/fresh-web/SKILL.md` |
| **SSRF / private network access** (localhost, LAN, cloud metadata, DNS rebinding, numeric and IPv6-embedded address tricks) | Only `http`/`https`; URLs with embedded credentials are rejected. The host is resolved once, every resolved address must be globally routable (loopback, private, link-local, multicast, reserved, carrier-grade NAT, IPv4 embedded in IPv6 including mapped/6to4/Teredo/NAT64 are refused), and the socket connects to that exact validated address, so there is no check-then-resolve gap. Local names (`localhost`, `.local`, `.internal`, `.home.arpa`) are refused up front. If any address of a name is non-public the request is refused. Off-switch: `FRESH_WEB_ALLOW_PRIVATE=1`. | `fresh_web/netguard.py`, `fresh_web/fetcher.py` |
| **A headless browser bypassing the SSRF guard** (JavaScript rendering: subresources, redirects, fetch/XHR, iframes, websockets, WebRTC, QUIC) | The browser's only way out is a proxy fresh-web runs on `127.0.0.1` for one render; it applies the NetGuard policy above to every `CONNECT` and plain-http request (resolve once, connect to the checked address). Loopback is not exempt from the proxy, QUIC is off and WebRTC may not use non-proxied UDP. The proxy is public-only even with `FRESH_WEB_ALLOW_PRIVATE=1`. Fresh temporary profile, sandbox on, hard timeout with the whole process tree killed, output and traffic caps. See [JavaScript rendering](#javascript-rendering). Off-switch: `FRESH_WEB_RENDER=off`. | `fresh_web/render.py`, `fresh_web/guardproxy.py` |
| **Redirects to internal targets** | Redirects are followed manually; every hop is re-validated (scheme, credentials, resolution, robots) and the number of hops is capped (`FRESH_WEB_MAX_REDIRECTS`, default 5). | `fresh_web/fetcher.py` |
| **Credentials or request bodies leaking through redirects** | When a redirect leaves the original origin (scheme, host or port, so also https to http), `Authorization`, `X-Subscription-Token`, `Cookie` and similar headers are dropped, and a request body is never resent: a 307/308 to another origin fails instead. | `fresh_web/fetcher.py` |
| **Code planted in the working directory** (a cloned repository with `fresh_web/__main__.py` or `json.py`) | `python -m` imports from the current directory first, so both launchers change to the plugin folder before starting Python; the Windows launcher also enforces Python 3.9+ for `py -3`. | `launcher/fresh-web`, `launcher/fresh-web.cmd` |
| **Oversized or hostile responses** (huge bodies, compression bombs, slow-loris, entity bombs, parser bombs) | Body read is capped (`FRESH_WEB_MAX_BYTES`, default 5 MB, compressed and decompressed); truncation is reported in the output. A watchdog enforces a hard per-fetch deadline (`FRESH_WEB_TIMEOUT`): it shuts the socket down even if the server keeps trickling header or body bytes, and the fetch fails with a timeout. PDF parsing scans linearly with a time budget per document, and objects packed in `/ObjStm` streams are indexed lazily (at most 100,000 entries, one 16 MB decompression budget), so an index that points every entry at the same region cannot multiply memory; deeply nested JSON falls back to plain text. HTML parsing and rendering are linear in the input (each table cell and definition-list term is rendered once, nesting-dependent indentation is capped), with a global render budget (nodes visited, characters produced) as a backstop that cuts the text short with a note. Injection flagging in `web_read` scans only the slice each call returns. In protocol revisions that still allow JSON-RPC batches, a batch with tool calls runs on the worker pool, not the input thread. Feed parsing has a tested entity-expansion fixture. Search backends run under a hard deadline so one slow engine cannot stall a call. | `fresh_web/fetcher.py`, `fresh_web/pdf.py`, `fresh_web/reader.py`, `fresh_web/feeds.py`, `fresh_web/search/engine.py` |
| **Abuse of third-party sites** | `robots.txt` is checked per origin and per redirect hop (cached six hours; a 5xx answer or no answer within the full 8-second robots timeout counts as complete disallow, as RFC 9309 asks, remembered in memory for two minutes only; a DNS, connection or TLS failure is reported as the page's own error and not remembered, and a robots timeout cut short by the page's remaining budget is the page's timeout) with RFC 9309 matching implemented in fresh-web, so every supported Python version behaves the same; per-host rate limiting (`FRESH_WEB_HOST_INTERVAL`, default 1 s); bounded parallelism in research. | `fresh_web/robots.py`, `fresh_web/ratelimit.py`, `fresh_web/research.py` |
| **Cache poisoning / tampering** | The cache stores raw parsed content, never sanitized output or envelopes: sanitization, flagging and enveloping run on every response, including cache hits, so a poisoned entry cannot bypass them. Entries are keyed by SHA-256 and verified against the stored key; reads fail soft (a corrupt entry is a miss); writes are atomic; size is bounded and entries expire (TTLs configurable). Error and binary responses are not cached. The cache directory is per-user; anyone who can write to it can already run code as that user. The cache only ever touches files it created: `<dir>/<namespace>/<40 hex>.json` (strict name match, nothing deeper) plus a `.fresh-web-cache` marker. A configured `FRESH_WEB_CACHE_DIR` that is non-empty and has no marker (a home folder, a project) is refused, never pruned or cleared, and the per-user default is used instead (`doctor` says so); symlinks and junctions are never followed, so pruning and `clear-cache` cannot delete anyone else's `.json` files. A cache from before markers is marked as soon as it is accepted. On POSIX the cache directory and every namespace directory must be owned by the current user and not be writable by group or others (a directory of the user's own with such bits is tightened to 0700; any other is refused like a foreign one, with the per-user default used and a `doctor` note); entries are deleted through a descriptor of the namespace directory opened with `O_NOFOLLOW | O_DIRECTORY` (`unlink(dir_fd=)`), or after a fresh `lstat` of it where that is unavailable. On Windows the directory ACLs of the user profile decide, no owner check is made. | `fresh_web/cache.py`, `fresh_web/reader.py` |
| **Dependency files and package lookups** (`package_intel`: a hostile lockfile in a cloned repository, hostile registry or advisory text, leaking internal package names) | Only files with a supported name are read (a project directory: top level and `requirements/`, not recursive; a symlink must resolve to the same kind of file), each up to 10 MB and 25 MB together; relative paths are refused. Only names and versions that match strict per-ecosystem patterns are kept, so arbitrary text in a file cannot reach a query. The requests are fixed API URLs on `api.osv.dev`, `pypi.org`, `registry.npmjs.org`, `index.crates.io` and `proxy.golang.org` with the name URL-encoded, through the same fetcher (NetGuard, deadline, size caps), paced per host, cached and bounded by one call budget. Packages from other registries or indexes and `GOPRIVATE`-style Go modules are never sent. Registry messages, advisory summaries and package names are cleaned, flagged and enveloped like page text. A failed OSV query is reported as unknown, never as "no vulnerabilities". | `fresh_web/lockfiles.py`, `fresh_web/pkgintel.py` |
| **Secret leakage** | No telemetry. Optional API keys are read from the environment and sent only to their own API host (Brave, Tavily); they are never forwarded when a redirect leads to another origin, and the Tavily POST body is never resent there. The default User-Agent carries no user data. | `fresh_web/config.py`, `fresh_web/search/keyed.py`, `fresh_web/fetcher.py` |

## Package lookups: what is sent

`package_intel` sends package names and exact versions, nothing else from the files it reads (no paths, file contents,
project names or hashes): to OSV.dev (`POST /v1/querybatch` with ecosystem, name and version; then `GET /v1/vulns/<id>`
per advisory) and, unless `registry: false`, to PyPI (`/pypi/<name>/<version>/json` and the project's release RSS),
npm (`/-/package/<name>/dist-tags` and `/<name>/<version>`), the crates.io sparse index (`index.crates.io`) and the
Go module proxy (`/@latest` and the latest `.mod`). Each of these services can see which packages and versions a
project uses, from your IP address, with the fresh-web User-Agent. Internal package names are a common leak: entries
resolved from another npm registry, a Poetry, uv or Pipenv source other than PyPI, or a non-crates.io source are
skipped and counted, and Go modules matching `GOPRIVATE`, `GONOPROXY` or `GONOSUMDB` are never sent. A private
package listed by name in `requirements.txt` or `pyproject.toml` cannot be told apart from a public one and is sent;
pass `content` without it, or `registry: false` plus such a filtered file, when that matters. Answers are cached in
the normal cache directory (registry data 6 hours, OSV answers 1 hour, advisory documents a week).

## JavaScript rendering

With `FRESH_WEB_RENDER=auto` (the default) an HTML page that yields almost no text and looks like an empty JavaScript
app shell is rendered once more with a Chrome, Edge or Chromium installed on the computer (`--headless=new
--dump-dom`). That browser runs a full JavaScript engine on an untrusted page, and on its own it would load
subresources, follow redirects, run fetch/XHR, open iframes and websockets without asking fresh-web, so it is fenced in:

**What it can reach.** Public addresses only, on any port, exactly like a normal fetch: `CONNECT host:port` (https,
wss) and absolute-form `http://` requests to a local proxy (`fresh_web/guardproxy.py`). The proxy validates the target
like the fetcher (http/https only, no credentials, IDNA2008 host), resolves the name once, refuses the whole name if any
address is non-public and connects to exactly the checked address, so there is no DNS-rebinding gap; the browser itself
resolves no names for its requests. Plain-http requests are rewritten to origin form with `Connection: close`, so a
reused connection can never carry a request for another host to the first host's address. The page's third-party hosts
(CDNs, APIs, analytics) and the browser vendor's own services (Google's for Chrome, Microsoft's for Edge, despite the
switches that turn background networking off) are reached this way.

**What it cannot reach.** Loopback (`127.0.0.0/8`, `::1`, `localhost` and `*.localhost`: the browser is started with
`--proxy-bypass-list=<-loopback>`, so loopback goes through the proxy and is refused there), private, link-local and
carrier-grade NAT ranges, cloud metadata (`169.254.169.254`, `metadata.google.internal`), multicast, reserved ranges and
IPv4 embedded in IPv6; `.local`, `.internal` and `.home.arpa` names; the proxy itself. UDP cannot go around the proxy:
QUIC/HTTP3 is disabled (`--disable-quic`) and WebRTC may not use non-proxied UDP
(`--force-webrtc-ip-handling-policy=disable_non_proxied_udp`). A web page cannot open `file:` URLs. With
`FRESH_WEB_ALLOW_PRIVATE=1` the fetcher may read private addresses, but the browser's proxy stays public-only: otherwise
the third-party JavaScript of any public page could reach your LAN, localhost services (a Docker API on
`127.0.0.1:2375`, say) or cloud metadata. A page whose own address is non-public (readable only because of that
option) is therefore never rendered: its unrendered text is returned with a note. These refusals were checked against a real Chrome: a page that fetched, embedded and opened websockets to `127.0.0.1`,
`localhost`, `[::1]`, `0x7f000001` and `169.254.169.254` got errors, and the local server saw no request.

**The browser process.** A fresh temporary `--user-data-dir` (the user's profile, cookies and logins are never used;
downloads land inside it), no extensions, sync, first-run, default apps, component updates or background networking,
and the browser's own sandbox stays on (`--no-sandbox` is never passed; on Linux as root Chrome then refuses to start,
and the page is read without rendering). A virtual-time budget and `--timeout` make it dump the DOM early; a hard
deadline kills the whole process tree. On Windows the browser is started suspended and joins a Job object with
kill-on-close before its first instruction runs, so no child it starts can escape the job, and the tree also dies if
fresh-web itself crashes (checked against a real Chrome: killing fresh-web mid-render left no browser process). If the
job cannot be created or joined (a restrictive parent job), the browser is still started and killed with
`taskkill /T`, which walks parent/child links and so can miss a child that was already orphaned; that is the weaker
path, and there is no kill-on-close then. On
POSIX it runs in its own process group, which is killed at the deadline; if the fresh-web server itself is killed there
is no kill-on-close job, and the browser ends by Chrome's own `--timeout` (it stops loading and exits), so a crashed
server leaves a browser behind for at most that long. The deadline is part of the `FRESH_WEB_TIMEOUT` of the whole
read: the render gets what the fetch left (a page that used most of it is read unrendered, with a note), and waiting
for a render slot, start-up, the run, the kill and the cleanup all fit in it; a profile directory that is still locked
is deleted in the background afterwards. Every wait during the kill and the cleanup shares one deadline taken from
the time reserved for it, and anything slower (stopping the proxy, a locked profile) finishes in a background thread.
A render that failed for a transient reason (timeout, busy slots, a failing page host) is not cached; one that will
repeat (no usable browser, a private page, a navigation the checks reject) is cached with its note, so the browser is
not restarted for the same answer on every read. The DOM read is capped at
`FRESH_WEB_MAX_BYTES`, the proxy at 10 times that (at least 20 MB) and 64 connections, and at most two renders run at
once. Memory: on Windows the Job object also limits the memory the whole browser tree may commit
(`JOB_OBJECT_LIMIT_JOB_MEMORY`; `FRESH_WEB_RENDER_MAX_MEM_MB`, default 2048 MB per render, `0` turns it off, smaller
values are raised to 256). An allocation past the limit fails, so the page's renderer dies of out-of-memory; the job
reports it (`JOB_OBJECT_MSG_JOB_MEMORY_LIMIT` on a completion port) and the render fails with a note, cached as a
deterministic outcome, instead of the page paging the machine to a crawl (checked against a real Chrome: a page
allocating 6 GB failed cleanly in about 2 s, a 1 GB page and ordinary pages rendered as before). Without a job (the
`taskkill` fallback above) there is no cap. On POSIX there is none either: `RLIMIT_AS` limits address space, not
memory, and Chrome reserves far more address space than it uses (V8's sandbox alone reserves a terabyte), so any
limit low enough to matter would stop it from starting; if you need a cap there, run the server under a cgroup limit
(for example `systemd-run --user --scope -p MemoryMax=4G ...`), which covers the browser it starts. Stopping the proxy
closes every connection it tracks, but a proxy thread blocked in the operating system's name lookup (which Python
cannot interrupt) or in a connect (at most `min(10 s, the render's budget)`) outlives the render by up to that long;
when the call returns, the thread finds the proxy stopped, closes the new connection without sending anything and
ends. It holds no browser and no profile.
Profiles live in a private per-user directory of the temp directory (`fresh-web-<uid>` on POSIX, created 0700 and
used only if it is a real directory owned by the current user, otherwise, e.g. when another user pre-created that
name, a fresh private `mkdtemp` directory is used instead; `fresh-web-<user name>` on Windows). A profile is
deleted after every render; one left behind by a killed fresh-web is swept after an hour, once per process before a
render slot is taken, with one attempt, only directories of the current user, never through a symlink. The
fallback `mkdtemp` directory is removed when the last render using it is done (if it is empty) and a later process
sweeps leftovers of a killed one after an hour (name `fresh-web-<uid>-<8 characters>`, owner-checked on POSIX).
On Windows `FRESH_WEB_BROWSER` must name an `.exe`: a batch file would run through `cmd.exe`, which re-parses the page
URL argument.

**Scope and robots.txt.** What holds: the page is first fetched the normal way, so every redirect hop of the
top-level URL is checked against `robots.txt` and, in `web_research`, against the domain scope. When a domain scope
(`include_domains` / `exclude_domains`) is active nothing is rendered at all: the unrendered text is returned with a
note, because the browser fetches the URL again on its own and could be sent out of the scope. What does not hold:
without a scope the browser loads the final URL itself, with its own User-Agent. An HTTP redirect, a script
(`location = ...`) or a meta refresh can send it to another public host, whose `robots.txt` nothing checks (only the
address policy applies), and a server can answer the browser's User-Agent differently from fresh-web's. Detection is
partial: the render is dropped (the unrendered text is returned, with a note) when
the proxy never saw the browser at all (see below), when the page host's own document request was refused or failed
(for https: every `CONNECT` to the page's host; for plain http: the page's own request), or for plain http answered
with HTTP 400 or more or with any redirect (fresh-web's own fetch already followed the redirects, so another answer is
another page; over https the status is inside the tunnel and invisible), or no answer, or when it has no recorded
answer at all, or when nothing at all was recorded for its host and port (Chrome's HTTPS upgrades are switched off
with `--disable-features`; a browser that loaded the page over https anyway, or went elsewhere, was not checked)
(the document request is matched by its percent-decoded path, the first request for it counts), when
the DOM is the proxy's own error text (`fresh-web proxy: ...`), when the dumped DOM has a `<base>`, `<link
rel=canonical>` or meta refresh pointing to another site that the fetched shell did not already contain, or when none
of the fetched page's own specific `<script src>` / `<link href>` values is left in the DOM (it is the DOM of another
page; values are compared as parsed attribute values, so `&amp;` re-serialisation does not matter, and generic ones
such as `/` or `favicon.ico` are ignored). "Another site" is judged without a public-suffix list: the same host
(ignoring `www.`) or a subdomain of the other counts as the same site, which is too generous for hosts under a shared
suffix that is not in the built-in list. That list (a few hosting suffixes whose tenants are different sites, not a
public-suffix list) is `s3.amazonaws.com`, `github.io`, `vercel.app`, `netlify.app`, `herokuapp.com`, `pages.dev`,
`blogspot.com`, `appspot.com`, `web.app`, `firebaseapp.com`, `azurewebsites.net`, `cloudfront.net`, `gitlab.io`,
`workers.dev`, `wordpress.com`, `onrender.com`, `fly.dev` and `glitch.me`: a tenant is not
the same site as the suffix, its parent or another tenant. IP literals are the same site only when equal. A check that the browser contacted the page's host at all exists, but it
rarely fires: the browser asks the page's own host first, before any redirect, so it only catches a browser that never
loaded the page, not a redirect. Over https the proxy sees only host names, and the order of its requests cannot tell
a redirect from a CDN request, so a navigation that avoids all of this (a target page that copies the shell's tags) is
not detected and its text is labelled with the original URL. The page's own subresource and API requests are never checked against
`robots.txt` or the domain scope, as with any browser. A page with a meta refresh, a password field or a bot
challenge is never rendered.

**A render that may not have finished.** A slow page host or CDN (it accepts the connection and never answers) makes the
browser stop at its own time limit and dump an empty or half-loaded DOM. When the browser reached that limit,
or a request got no answer before the end, the result is treated as transient: not cached
(the next read tries again), and neither "no more text" nor "a different page" is recorded as a fact about the page.
A render that added text but is incomplete in this way is returned with the note "rendered page may be incomplete"
and is not cached either. A render that finished cleanly with an empty page is a result and is cached (only the
navigation checks treat an empty DOM as unfinished). Interim 1xx responses (103 Early Hints, and 101 too: Upgrade is stripped from forwarded
requests, WebSockets go through CONNECT) are skipped by the proxy, so the recorded status of the page is its final one;
more than 8 in a row is a deterministic failure. Plain-http pages on HSTS-preloaded TLDs (`.app`, `.dev`, `.page`, `.foo`, `.new`, `.bank`, `.insurance`, `.day`,
`.esq`, `.mov`, `.zip`, `.nexus`, `.phd`, `.prof`, `.boo`, `.rsvp`, all verified as whole TLDs in Chromium's preload list,
including `web.app`, `pages.dev`, `workers.dev`, `fly.dev`) cannot be rendered: Chrome upgrades them to https
internally, so the proxy never sees the plain-http request (a `CONNECT` to the page's host and port is not that request: an http
page whose only records are tunnels was loaded over https, e.g. HSTS on a non-default port, and fails the same way). That outcome is deterministic and cached, not retried.
Only clearly deterministic outcomes are cached for `FRESH_WEB_READ_TTL`. Outcomes that depend on this machine (no
browser found, a proxy policy) are never cached, so installing a browser or removing a policy takes effect at once.

**A browser that does not use the proxy.** Chrome and Edge enterprise policies (`ProxyMode`, `ProxyServer`,
`ProxySettings`, `ProxyPacUrl`) override `--proxy-server`; with one in force page JavaScript could reach the LAN
directly. Two defences: (1) at discovery, fresh-web looks for such policies where that is cheap (Windows registry
`HKLM` and `HKCU` `SOFTWARE\Policies\Google\Chrome` / `Chromium` / `Microsoft\Edge` / `BraveSoftware\Brave` /
`Vivaldi`; Linux `/etc/opt/chrome/policies/managed/*.json`, `/etc/chromium/policies/managed/*.json`,
`/etc/chromium-browser/policies/managed/*.json`, `/etc/opt/edge/policies/managed/*.json`,
`/etc/brave/policies/managed/*.json`; every location is read whatever browser is used, `FRESH_WEB_BROWSER` included,
so a proxy policy of any of them disables rendering)
and, if one is found, renders nothing; `python -m fresh_web doctor` and the page note say why. macOS managed preferences
are not inspected. (2) For every render, an empty proxy log means the browser did not use the proxy, and the render is
dropped with a note, whatever the DOM looks like. Neither is airtight: a policy somewhere else, or a proxy-using
browser that also reaches a network directly (`ProxyBypassList`-style settings are not read), is not caught; if you
run a managed browser, set `FRESH_WEB_RENDER=off`.

**Hostile markup.** The rendered DOM is page-controlled markup: Chrome writes the text of `<xmp>`, `<noscript>`,
`<iframe>`, `<noembed>` and `<noframes>` unescaped, so a page can put any raw tag soup there (half a million
`<script ` openers, say). Every scan of the fetched shell and of the DOM (the app-shell heuristic, the fingerprint of
the shell's script / link values and their search in the DOM, the base / canonical / refresh targets, the
"near-empty DOM" check) is linear in its input, at most 400,000 characters: tags are read one at a time with their
attributes ending at the next `>` (as an HTML tokenizer does), patterns run only inside one tag or at one position,
and an end tag that is missing is searched for once, not again from every opener. The DOM's own script / link values
are read outside comments and outside the raw text of script, style, xmp, noscript, iframe, noembed, noframes,
textarea and title elements, so tags a page wrote there do not count as its own. These scans run under the GIL, so a
super-linear one would stall every other tool call; the tests time each of them on 400 KB of adversarial input.

**What it does not defend against.** A browser exploit: rendering executes untrusted JavaScript in your installed
browser; its sandbox and the throw-away profile are the defence, so keep the browser updated, or set
`FRESH_WEB_RENDER=off`. A page that navigates itself to another public site in a way the checks under "Scope and
robots.txt" do not catch: its text would be read under the original URL (only public addresses, never internal ones). Text hidden by script-applied styles, complex selectors, media queries or external stylesheets: hidden-text removal reads only attributes, inline styles and simple `<style>` rules, so such text can reach the output (still inside the envelope and flagged). While a render runs, another local
process could use the proxy, but it would only reach public addresses, which it can do anyway.

## Known limits (read before relying on it)

- Injection flagging is heuristic. It will miss novel phrasing and may flag harmless text. It is a speed bump and a
  signal to the model, not a guarantee. The envelope and the model's own judgment remain essential. Never give the
  model privileges you would not give to the web pages it reads. Patterns aim at text addressed to an AI ("ignore
  previous instructions"), so ordinary prose such as "ignore the messages about skipped tests" is not flagged.
- Look-alike detection for fake envelope tags covers common confusables, not every Unicode homoglyph; the random
  id in the closing tag is what actually ends an envelope.
- The fetch deadline covers connecting, TLS, headers and body, but not the operating system's DNS lookup, which
  cannot be interrupted from Python.
- The guard protects fetches made by fresh-web, and the browser it starts for JavaScript rendering. It does not
  sandbox the MCP client or other tools.
- With `FRESH_WEB_ALLOW_PRIVATE=1` the SSRF protection is off for page reads (not for the rendering browser: its proxy
  stays public-only and a private page is not rendered). A SearXNG URL you configure is contacted even if it is private, by design.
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
(`tests/test_hostile_input.py`), and the JavaScript fallback (`tests/test_render.py`): the app-shell heuristic,
the proxy's address policy on a fake resolver (loopback, private, metadata, rebinding and malformed targets refused;
public ones dialled at the checked address), CONNECT and plain-http handling, browser discovery, and the browser
lifecycle with a fake browser script (safe switches, traffic through the proxy, a private page never rendered and
`FRESH_WEB_ALLOW_PRIVATE` never opening the proxy, navigation detection including the proxy's own error page, upstream
error statuses, a browser that ignores the proxy, browser proxy policies, same-site and escaping rules, timeout killing the
whole process tree within the budget, Windows job-object fallbacks and memory cap, output cap, profile cleanup, per-user
directory and sweep rules, linear-time bounds for every markup scan), plus rejection of ambiguous request
framing (bare CR/LF, conflicting Content-Length, Transfer-Encoding with Content-Length) by the proxy.
