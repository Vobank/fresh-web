# Research quality: benchmarks and history

[Back to README](../README.md)

Detailed record of how the `web_research` relevance rules were measured and tuned (moved out of the README).

`web_research` picks passages without an LLM, so its relevance is measured offline: 44 questions in 14 languages
(en, ru, de, es, fr, pt, it, ja, zh, ko, ar, uk, tr, pl), each with 3–5 recorded pages labelled on- or off-topic and,
for on-topic pages, the passage that answers the question. Many are known hard cases: questions typed without
accents, "how does X work", Chinese and Japanese without spaces, Arabic articles, Turkish suffixes, acronyms (TEM, CES)
and names made of common words (La Liga, Die Hard). The real pipeline runs on them with a fake search engine and reader.

The relevance rules were developed on that benchmark, so it alone would flatter them. Two more sets check it:

- a **held-out set** (87 questions in the same 14 languages, 176 pages, each with an off-topic page) written by reviewers
  to catch rules that only fit the benchmark: names that look like other names or words (Indiana / India, Colombia /
  Colombo), titles made of common words, Japanese katakana names and Polish names in other cases;
- the **probes** (`bench/probes`, 84 questions, one page each, on- or off-topic) of three later reviews: 39 Japanese
  katakana words against their other spellings (ウイルス / コロナウィルス, キレイ / きれい) and near-misses (スペイン / スペース,
  インド / オンライン), 10 Polish case forms (w Niemczech / Niemcy, Gdańska / Gdańsk), 11 country names against their
  adjectives (Germany / German, España / españoles, Brasil / brasileiro; Indiana / Indian, Colombia / Colombo), and
  German, Russian, English, Spanish and French controls, and 10 Russian questions on names written in Cyrillic (питона
  on python.org, джаву on java.com, гитхаб on docs.github.com; код / code.org, правда / pravda.sk, питания / python.org,
  a platform's name alone or with a year on a user's page of github.com or wikipedia.org, айфон on a MacBook page of
  apple.com as negatives).

**None of the three is an untouched test set: all of them were used during development.** Reviews #24–#27 added rules
for the held-out set's misses; they reached 95.8 % precision there but made the probes worse than the rules of 86b0a3a
(38 of 60 right against 42). An ablation then switched every rule added since 86b0a3a on and off over all three sets,
also with the hard name gates replaced by soft penalties (no better: ×0.6 changes nothing, ×0.7 and up lets more
off-topic pages through than it saves). Rules that did not save at least two questions of the 191 were removed (the
short-passage penalty, hyphen-less names, the how-word of "how does X work", the English "used / matter / mean" frame
verbs, the bare-stem and k/c locative exceptions for Polish names, the middle-dot part check for katakana), and the
defects the probes found were fixed (katakana compounds, abbreviations that keep the rest of the word in order, emphasis
katakana such as キレイ, Polish -czech/-szech/-rzech locatives). The benchmark and held-out numbers went down a little
with the removed rules, and their test floors were lowered to match. The next review (#29) replaced the katakana
abbreviation rule with a short list (the generic one took スマイルホーム for スマホ), counted a katakana word only inside
one katakana word of the page (インデックスファンド is not インド), and restored three Polish forms (Gdańska / Gdańsk, w
Pradze / Praga, w Polsce / Polska but not "Polski Fiat"), adding its three Polish questions to the probes. Review #30 found that names, which had lost the stem rule, no longer
matched their adjectives ("German minimum wage" was dropped for "minimum wage in Germany", a regression against
86b0a3a); a name now matches its demonym (Mexico / Mexican, España / española, России / российский), and its eleven
questions joined the probes. The probes were used for these fixes too, so they are not less tuned than the other two
sets.

| Measure | Benchmark (44 q, 143 pages) | Held-out (87 q, 176 pages) | Probes (84 q, 84 pages) | All three (215 q) |
|---|---|---|---|---|
| Off-topic filter precision (dropped pages that were off-topic) | 88.7 % | 94.6 % | 75.7 % | 88.4 % |
| Off-topic filter recall (off-topic pages dropped) | 85.5 % | 80.5 % | 96.6 % | 84.8 % |
| On-topic pages kept | 93.2 % | 95.5 % | 83.6 % | 91.8 % |
| Golden recall@3 (answer passages among the 3 best passages) | 92.0 % | 96.0 % | 83.6 % | 91.4 % |
| Hit@1 (best passage contains an answer) | 97.7 % | 96.6 % | 83.6 % | 93.0 % |

Precision / recall / on-topic kept / recall@3 of the rules of 86b0a3a (before the benchmark existed), of 9af51f7
(before the ablation) and now, on the same sets (the 74 probes and 205 questions before the Cyrillic-name probes):

| Set | 86b0a3a | 9af51f7 | Now |
|---|---|---|---|
| Benchmark | 78.4 / 72.7 / 87.5 / 87.5 % | 92.3 / 87.3 / 95.5 / 94.3 % | 88.7 / 85.5 / 93.2 / 92.0 % |
| Held-out | 84.8 / 64.4 / 88.8 / 88.5 % | 95.8 / 79.3 / 96.6 / 96.6 % | 94.6 / 80.5 / 95.5 / 96.0 % |
| Probes | 52.8 / 86.4 / 67.3 / 67.3 % | 41.0 / 72.7 / 55.8 / 55.8 % | 72.4 / 95.5 / 84.6 / 84.6 % |
| All three | 75.2 / 70.1 / 83.4 / 82.2 % | 81.6 / 81.1 / 86.9 / 84.4 % | 88.5 / 84.1 / 92.1 / 91.8 % |

**A blind check.** After the ablation, 80 more questions in 12 languages (282 pages, 60 % on-topic, realistic
confusers) were written by someone who never saw the code, and the result was measured once. That set is kept out of
the repository so it cannot be tuned on. Precision / recall / on-topic kept / recall@3 there: 86b0a3a 64.6 / 56.1 /
79.2 / 79.0 %, after the ablation 67.7 / 58.8 / 81.0 / 79.0 % (the same after reviews #29
and #30). So the
rules help a little on unseen questions, much less than the tables above suggest, and a lexical filter still lets
roughly two in five off-topic pages through: treat `web_research` passages as candidates to check, not as verified
answers.

The held-out recall is the realistic weak spot: the filter still lets through off-topic pages that share most of the
question's words (a dark-energy page for "Who discovered dark matter?"). Five of the probes' nine on-topic misses are
katakana words a page writes in Latin letters, hiragana or kanji (グーグル / Google, カツオ / かつお, ホタル / 蛍), which only a
dictionary would fix; one is GitHub's help page for «Как удалить репозиторий на гитхабе?» (a platform is never a thing's
own site, see below).

A question in a non-Latin script (Russian, Ukrainian, Japanese, Chinese, Korean, Greek...) is matched against an English
page only when the question is about nothing but a version, a release, what is new, a download, an install or an
update of a program (`_release_question`, `_release_terms`) and the page is that program's own release page (`_named_site`): python.org/downloads/
for «Какая последняя версия питона?», python.org/downloads/windows/ for «Как установить питон на виндовс». The page is
then checked for the question's names, as the page writes them, and its numbers only, since it cannot contain the
question's own words. Whether a question is in a non-Latin script is decided as for the search region (most of its
letters, or its function words: «Как настроить nginx reverse proxy» is Russian); an English question with one foreign
word ("Python Москва meetup 2026") is judged by all its words. "Nothing but" is literal: apart from the program's
name(s), the words a release question asks with (как, где, какая, последняя, новая, что нового, когда, вышел, версия,
скачать, установить, обновить, для, на, в; their Ukrainian and Greek forms; 最新, バージョン, インストール, 方法, 版本,
安装, 버전, 설치, 방법), version numbers, years and stopwords, the question has no other word. Any other word (сервер,
драйвер, видеокарты, телефоне, моды, шрифты, пароль, пакет, 安卓) is what the question is about, which the release page
does not answer, so «Как установить моды на майнкрафт» or «Как скачать убунту сервер» is judged as on any other site
(review #16). A question about removing the program (удалить, деинсталлировать, видалити, アンインストール, 설치 제거,
卸载) is never one; 发布 (also to publish or deploy) is no release word. The program is named in Latin letters or, for Russian
and Ukrainian, through a short list of about 80 names written in Cyrillic (`_CYRILLIC_NAME_TABLE`: «питона»,
«пайтоні», «джаву», «джанго», with the thing's other sites such as rust-lang.org or nodejs.org), in their singular case
forms. It is a list, not a rule: comparing any Cyrillic word with the site's name by sound took ordinary words for
names (код / code.org, правда / pravda.sk, сигнал / signal.org), and names that are mostly everyday words (опера, хром,
зум, свифт, федора, докер) are not on it. A product's maker's site does not count as the product's (apple.com for
айфон, microsoft.com for віндовс); a maker whose site is mostly about the one product (mozilla.org for фаерфокс,
openai.com for чатгпт, epicgames.com for фортнайт) counts only on pages whose path names the product, also when the
question names the maker itself («мозиллу» does not take Mozilla VPN's download page). A site name of
one or two letters counts only on its known domain (go.dev, mi.com: not go.com or comune.mi.it). A platform of other
people's pages (GitHub, Wikipedia, YouTube, Reddit, Steam, a store, a portal) is never a thing's own site, except the
apps Discord and Figma on their own download and release pages (the owner's decision, 04.12); a
forum, a mailing list or a bug tracker (discuss.*, discourse.*, mail.*, bugs.*, bugzilla.*, …/t5/…) and a blog post, a
store, a marketplace, an app directory or a press release are never its release page, a page on another project's subdomain (kafka.apache.org, jdbc.postgresql.org, developer.nvidia.com) is not the thing's, and an install page counts on the site's own host only (not docs.python.org/3/installing/, "Installing Python Modules"); a title's numbers are read before the site's suffix ("What's New In Python 3.14 — Python 3.15.0 documentation" is about 3.14). The page must have every
version-like number of the question ("3.14", "24.04", "PHP 8"; not a generic one such as "4K" or "на PC", nor a year
given as a date, «в 2026 году»), in its title when the title has numbers, read as the question's numbers are, one
digit too ("Unity 6" does not answer «Что нового в юнити 2022», "PHP 8 ChangeLog" not «Что нового в PHP 7»); with another name or number to test, the
thing's own name is required but not counted («Как установить Python в Docker на Windows» needs Docker). Otherwise the
page is judged by the question's words, as on any other site.

This is the narrowed form of a wider rule (any page of the named site; a platform's or forum's page with another name
of the question in its title; product, store and model-year pages): fifteen review rounds each found a new kind of
wrong page that rule made on-topic (titles in Title Case on a platform, store and marketplace pages, a maker's other
products, Cyrillic model numbers such as «а54», model years, bug trackers), and patching each kind did not converge.
Known misses: «мак» (a poppy) is not a name, so «Как скачать питон на мак?» is judged as before (python.org's macOS
page is not taken); a question that names no platform takes another platform's release notes of the thing («Что
нового в фаерфокс 132» and Firefox for Android 132's; «Что нового в андроид 14» and Android Studio's release notes,
which name Android 14), and a second name in the text of the thing's other release page counts («Как установить
питон на линукс» and python.org's Windows page, which mentions Linux), as the same question in Latin letters always
did; a
few names on the list are everyday words too («питон», the snake; «раст», also the game; «котлин»; «нода», IT slang
for a cluster's node; «ноды» is left out, mostly the plural); a name in the plural is not matched; katakana names
(パイソン) are not matched to Latin ones; other English pages for such a question are still skipped as off-topic.

Passages leave out repeated paragraphs and the
blocks that were mostly links in the page's HTML (tag lists, "More on this story" teaser cards), so the `max_chars`
budget goes to the article text.

Run it with `python -m fresh_web.bench` (all three sets, per-language and per-hard-case tables; `--set held-out` or
`--set probes` for one set, `-v` lists every miss, `--json` for scripts). It takes well under a second and needs no
network; a unit test fails if any number of any set drops below its floor (exactly one more miss than now).

