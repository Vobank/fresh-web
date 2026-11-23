# Changelog

All notable changes to this project are documented in this file.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- Offline research-relevance benchmark: `python -m fresh_web.bench` runs the real `web_research` pipeline on 44
  recorded questions in 14 languages (143 pages labelled on/off-topic, with the passage that answers each question;
  hard cases include accent-less questions, "how does X work", CJK without spaces, Arabic articles, Turkish suffixes,
  acronyms and names made of common words) and prints off-topic filter precision/recall, golden recall@3, hit@1,
  per-language and per-hard-case tables and the time taken. Current numbers: precision 88.7 %, recall 85.5 %,
  on-topic pages kept 93.2 %, recall@3 92.0 %, hit@1 97.7 % (first measured: 78.4 / 72.7 / 87.5 / 87.5 / 97.7 %;
  92.3 / 87.3 / 95.5 / 94.3 / 100 % before the review #28 ablation removed rules fitted to it).
  A held-out set (`bench/holdout`, now 87 questions and 176 pages), written by a reviewer after the first round of
  tuning, is evaluated alongside it (`--set` picks one set). It is not untouched: four rules were narrowed after its
  first measurement, and four rounds of reviewer probes were added to it and handled later, so its first
  measurement is the unbiased one: precision 90.6 %, recall 50.9 %, on-topic kept 94.9 %, recall@3 95.6 %, hit@1
  94.7 % (57 questions). Now: 94.6 / 80.5 / 95.5 / 96.0 / 96.6 %. A third set, the review #28 probes
  (`bench/probes`, 60 questions with one page each: katakana spellings and near-misses, Polish case forms,
  controls), measured 50.0 / 83.3 / 64.3 / 64.3 % (precision / recall / on-topic kept / recall@3) with the rules of
  86b0a3a, 42.9 / 66.7 / 61.9 / 61.9 % before the ablation and 68.0 / 94.4 / 81.0 / 81.0 % now; all three together
  (191 questions) 75.5 / 69.4 / 83.6 / 82.4 → 84.9 / 80.6 / 89.5 / 87.6 → 88.2 / 83.8 / 91.8 / 91.3 %. All three sets
  were used during development; none is an untouched test set. A unit test fails when any number of any set drops
  below its floor (one more miss than now; the benchmark floors were lowered with the removed rules).
- Domain scoping: `web_search` and `web_research` accept `include_domains` and `exclude_domains` (up to 10
  hostnames each; a domain matches itself and its subdomains, never look-alikes such as `evilpython.org`;
  internationalised names are compared in punycode as IDNA2008 writes them; exclusion wins). Engines that support
  it get `site:` / `-site:` in the query (DuckDuckGo one query per site, up to 3; Bing News, Google News and Brave
  `(site:a OR site:b)`; Tavily its `include_domains` / `exclude_domains` parameters); Wikipedia is skipped when it
  cannot match. Results are always post-filtered, `web_research` filters candidates before reading, and an
  empty scoped result says why (how many results were filtered out, or that every included domain is excluded).
  The command line has `--include-domain` / `--exclude-domain` for `search` and `research`.

### Changed
- `web_research` relevance, measured with the new benchmark (off-topic filter precision 78.4 → 92.3 %, recall
  72.7 → 87.3 %, on-topic pages kept 87.5 → 95.5 %, recall@3 87.5 → 94.3 %, hit@1 97.7 → 100 %):
  - inflected and derived words match by a shared beginning of 5+ letters and three quarters of the word
    (Turkish paneli ~ panelleri, Polish fotowoltaika ~ fotowoltaiczna, Portuguese descobriu ~ descobrimento), and
    Arabic ta marbuta before a pronoun suffix or plural (رواية ~ روايته);
  - "how does X work" also drops the how-word itself ("Jak działa fotowoltaika?") and is recognised in Chinese
    (如何工作), Korean (어떻게 작동하나요) and Arabic (كيف تعمل);
  - words that frame a question rather than name its topic (year, season, "used for", "matter", "mean" in 10
    languages; in German the lower-case word after the question word, as in "Wie hoch ist …", "Was verdient …") are
    no longer required while two other terms are left;
  - the bigrams of one kana or Hangul word count as one term (ラーメン no longer outweighs 発祥);
  - a page with none of the question's names (capitalised words not at the start of a sentence: Токио, DSGVO)
    is off-topic, however many generic words it shares;
  - passages under 200 characters lose part of their score, so a one-liner that merely names the topic no longer
    outranks the paragraph that explains it;
  - narrowed after the held-out set showed overfitting: the stem rule no longer applies to names (Indiana is not
    Indian, Colombia not Columbia) nor matches a shorter page word (capital is not capita; nüfusu ~ nüfus still
    does), the German frame word is dropped only from a question that reads as German, "used", "matter" and
    "mean" frame a question only as verbs ("used cars" keeps "used"), and names compare without hyphens or dashes
    (Wi-Fi = WiFi) with U+2010/U+2011 read as "-";
  - review #24: each language's frame words apply only to a question in that language (recognised by
    `question_language` or, when too short, by one of its own function words), so Spanish "usa" no longer drops the
    USA from "population of the USA in 2023" and Italian "serve" no longer drops the English verb; the question's
    names are picked before frame words are removed and are never frame words, and a page writing "US" or "United
    States" matches the name "USA" (likewise "UK"); English "matter", "mean" and "used" are frame words only after an
    auxiliary ("why does it matter", "what does X mean", "is X used for") or in "used for/to/as", so "Who discovered
    dark matter?" and "How to calculate the mean in Excel" keep them. The reviewer's probes were added to the
    held-out set (two of them, dark matter and the mean in Excel, are still misses: the off-topic page shares two of
    three terms). Benchmark unchanged; held-out (61 questions) precision 95.3 → 95.6 %, recall 67.2 → 70.5 %,
    on-topic kept 96.8 %, recall@3 96.7 %, hit@1 93.4 → 96.7 %.
- Domain scoping, review #24: internationalised names follow IDNA2008 instead of Python's IDNA2003 codec
  (`straße.de` is no longer `strasse.de`, Greek final ς no longer σ); a name with invisible joiners (ZWJ, ZWNJ), a
  soft hyphen or other characters a hostname cannot have is rejected instead of having them silently deleted, and an
  IP address gets a clear error. `web_research` no longer cites a page whose redirect leaves the domain scope: it is
  listed as unread ("redirected outside the domain scope"). DuckDuckGo's per-site queries (up to 3, still one after
  another) return the results of the finished ones after 12.5 s instead of all being lost to the 15-second backend
  deadline, and the search cache key no longer depends on the order of the domains.
- Domain scoping, review #25: the fetcher connects to exactly the host the scope checked. Python's `idna` codec
  (IDNA2003), which `http.client` and `getaddrinfo` use, maps full-width letters to ASCII, deletes soft hyphens and
  turns ß into ss, so `https://ｅxample.com/` and a host with a soft hyphen passed `exclude_domains: ["example.com"]`
  and still fetched example.com. Every URL's host (also for `web_read`) is now converted once, with the mapping
  browsers apply, to the IDNA2008 ASCII form the scope compares, and that name goes to the connection, the address
  check, SNI and the Host header; a host with a soft hyphen, an invisible joiner or a symbol is refused with a clear
  error. A non-ASCII result host is also judged in Python's IDNA2003 reading: excluded if either reading is
  excluded, included only if both are. Each redirect hop of a `web_research` read is checked against the scope
  before it is contacted, so an excluded host and its robots.txt are never asked for. When some of a backend's
  per-site queries fail or time out, its entry under "Failed" says so ("2 of 3 site queries failed or timed out:
  …; results are incomplete") and the outcome is not cached; a backend whose answer is no longer awaited tries no
  further endpoint.
- `web_research` relevance, review #25: a katakana word of 3+ characters counts as a name, which a page must have
  (most of its bigrams, or its first one, which an abbreviation such as スマホ for スマートフォン keeps):
  東京スカイツリーの高さは? no longer keeps the 東京タワー page, nor ディズニーランドの入場料は? the USJ one.
  Names in a question that reads as Polish match inflected forms under a stricter rule than other words
  (populacja Krakowa ~ w Krakowie; Indiana is still not Indian, Colombia not Colombo). The four probes were added to
  the held-out set. Benchmark unchanged; held-out (65 questions) precision 93.6 → 95.9 %, recall 67.7 → 72.3 %,
  on-topic kept 95.5 → 97.0 %, recall@3 95.4 → 96.9 %, hit@1 95.4 → 96.9 %.
- `web_research` relevance, review #26: a katakana word the question needs is also found where a page spells it
  another way: in hiragana (タバコ / たばこ, ジャガイモ / じゃがいも), as another katakana variant (ウイルス / ウィルス,
  ヴァイオリン / バイオリン, with or without the long-vowel mark), half in kanji (タマネギ / 玉ねぎ, じゃが芋), or as a
  common alias (パソコン / PC, テレビ / TV); the word is still required, so the page next to it (お酒と健康 for the
  tobacco question, 犬の寿命 for the PC one) is still dropped. A name in a Polish question matches its case forms by
  stem: one case ending (noun or adjective) is taken off both words and the stems must be equal (Krakowa ~ Krakowie
  ~ Kraków, Kolumbii ~ Kolumbia; a page's bare nominative counts only for names in "-ów", so this is not fully both
  ways, see review #27), instead of a shared beginning, so "Kolumbia" no longer matches
  "Kolumbem" (Columbus); Indiana is still not Indian, Colombia not Colombo. The reviewer's thirteen probes (ten
  Japanese, three Polish) were added to the held-out set; one is still a miss (Ile mieszkańców ma Kraków? against a
  page saying "w Krakowie mieszka": the noun and the verb do not share a stem). Benchmark unchanged; held-out
  (78 questions) precision 88.1 → 95.2 %, recall 75.6 → 76.9 %, on-topic kept 90.0 → 96.2 %, recall@3 89.7 → 96.2 %,
  hit@1 89.7 → 96.2 %.
- Host names, review #26: the punctuation IDNA2008 allows in context is accepted (the Catalan middle dot between two
  l's, `il·lustracio.cat`; the katakana middle dot in a label with kana or kanji; the Greek keraia; the Hebrew geresh
  and gershayim), and the error for a host or domain that cannot be a hostname names the character
  ("it has U+00AD (soft hyphen), which a hostname cannot contain"). A trailing dot is dropped before connecting, as
  browsers do, so `https://example.com./` is fetched from example.com and its certificate matches. The robots.txt
  request of a scoped `web_research` read checks each of its redirect hops against the scope too (a robots.txt that
  redirects out of scope counts as unavailable, for that request only), so an excluded host is never asked for its
  robots.txt either. A partial site-query note no longer repeats a bare reason ("2 of 3 site queries timed out;
  results are incomplete").
- `web_research` relevance, review #27: the review #26 spellings found a katakana name inside ordinary Japanese
  text (オランダ in 読んだ / 住んだ, so a 日本の歴史 page passed for オランダの歴史; イタリア in 書いた本, ドイツ in
  どいつもこいつも, トマト in キャベツとまとめて). Another katakana spelling now counts only as a whole katakana word
  (ウィルス, バイオリン, ﾗｰﾒﾝ, a dash typed for ー; a ー inside a word or at the end of a short one is kept, so ビール is
  not ビル, スキー not スキ), and hiragana and kanji forms only from a short list of words a page writes that way
  (たばこ, じゃがいも / じゃが芋, 玉ねぎ, 人参, しょうが, …), as a whole word (a particle may follow: たばこの, not
  しょうがない; 人参を, not 100人参加); there is no generic half-kanji rule any more. PC / TV also match full-width
  ＰＣ / ＴＶ. The review's cases and ten more (いくら for イクラ, ぶら下がる for ブラジル, 見たい for ネクタイ, …) are
  unit tests next to the spellings that must still match; nine of them were added to the held-out set. Polish: a
  genitive name in the question also matches a nominative page for names in "-sk" (Gdańska ~ Gdańsk), and the
  k/c, g/dz change of the locative is undone (w Polsce ~ Polska, w Pradze ~ Praga); "Mario" is no longer a case
  form of "Maria". Other names that drop a soft ending in the nominative are still a miss (Wrocławia ~ Wrocław,
  Berlina ~ Berlin). Benchmark unchanged; held-out (87 questions; before the change) precision 93.8 → 95.8 %,
  recall 70.1 → 79.3 %, on-topic kept 95.5 → 96.6 %, recall@3 95.4 → 96.6 %, hit@1 93.1 → 96.6 %.
- `web_research` relevance, review #28 (ablation): every rule added since 86b0a3a was switched on and off over the
  three sets, and the hard name gates were also tried as soft penalties (×0.6 decides nothing differently, ×0.7 and
  up lets more off-topic pages through than it keeps on-topic ones, so the gates stay hard). Rules that did not
  decide at least two of the 191 questions were removed, reverting parts of the entries above: the short-passage
  penalty (one benchmark hit@1), names compared without hyphens (only the held-out Wi-Fi 7 page; U+2010/U+2011 are
  still read as "-"), the how-word of "how does X work" (only "Jak działa fotowoltaika?"), the English "used /
  matter / mean" frame verbs (two benchmark questions against one held-out question the other way), the Polish
  bare-stem exceptions for "-ów" and "-sk" and the k/c, g/dz locative (none needed; "w Polsce" matched the
  adjective "Polski" on an off-topic probe), and the katakana middle-dot part check. Kept, each deciding 2–21
  questions: the Latin/Arabic stem rule, the other frame words and the German frame word, the Chinese/Korean/Arabic
  how-it-works verbs, kana/Hangul grouping, both name gates, no stem rule for names, Polish case endings, USA/UK
  aliases and the katakana spellings. Fixed from the probes: a katakana compound ending with the question's word
  counts (コロナウィルス for ウイルス; 4+ letters, so マインド is not インド); the abbreviation test needs the rest of the
  word in order, not just the first bigram (スマホ ~ スマートフォン, but no longer スペース ~ スペイン, フライト ~ フランス,
  アメーバ ~ アメリカ, オンライン ~ インド); emphasis katakana match their usual forms (キレイ / きれい / 綺麗, オススメ /
  おすすめ, イライラ, カワイイ, ステキ); a Polish plural name's locative matches it (w Niemczech ~ Niemcy, we Włoszech ~
  Włochy, na Węgrzech ~ Węgry). Benchmark 92.3 / 87.3 / 95.5 / 94.3 → 88.7 / 85.5 / 93.2 / 92.0 %, held-out 95.8 /
  79.3 / 96.6 / 96.6 → 94.6 / 80.5 / 95.5 / 96.0 %, probes 42.9 / 66.7 / 61.9 / 61.9 → 68.0 / 94.4 / 81.0 / 81.0 %
  (precision / recall / on-topic kept / recall@3).
- Host names, review #27: the katakana long-vowel mark is of no script (RFC 5892), so it does not allow a middle
  dot (`ー・ー.jp` is rejected); Arabic-Indic and extended Arabic-Indic digits may not be mixed in one label (A.8,
  A.9); a second trailing dot is an empty label (`example.com..` is rejected, one trailing dot is still dropped). A
  robots.txt that redirects out of a scoped `web_research` call's scope is remembered for the rest of that call,
  so its other pages on the host do not ask for robots.txt again.

### Security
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
