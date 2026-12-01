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
| Off-topic filter precision (dropped pages that were off-topic) | 88.7 % | 94.6 % | 77.8 % | 89.0 % |
| Off-topic filter recall (off-topic pages dropped) | 85.5 % | 80.5 % | 96.6 % | 84.8 % |
| On-topic pages kept | 93.2 % | 95.5 % | 85.5 % | 92.2 % |
| Golden recall@3 (answer passages among the 3 best passages) | 92.0 % | 96.0 % | 85.5 % | 91.9 % |
| Hit@1 (best passage contains an answer) | 97.7 % | 96.6 % | 85.5 % | 93.5 % |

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
question's words (a dark-energy page for "Who discovered dark matter?"). Five of the probes' eight on-topic misses are
katakana words a page writes in Latin letters, hiragana or kanji (グーグル / Google, カツオ / かつお, ホタル / 蛍), which only a
dictionary would fix.

A question in a non-Latin script (Russian, Japanese, Chinese, Korean, Arabic...) is matched against English pages only
through the names it writes in Latin letters, with its numbers, and only on the named thing's own site (python.org,
devguide.python.org for «Какая последняя стабильная версия Python»): an English page cannot contain the question's
Russian words, and a lone name such as "Python" on any other site is too weak a match. Whether a question is in a
non-Latin script is decided as for the search region (most of its letters, or its function words: «Как настроить nginx
reverse proxy» is Russian); an English question with one foreign word ("Python Москва meetup 2026") is judged by all
its words. A Russian or Ukrainian question
may also write the name in Cyrillic («версия питона», «пайтоні», «джаву», «джанго»): a short list of about 80 such
names (`_CYRILLIC_NAME_TABLE`, with the thing's other sites such as rust-lang.org or nodejs.org) counts like the Latin
name, in its singular case forms. A product's maker's site does not count as the product's (apple.com for айфон,
microsoft.com for віндовс): three reviews found its pages to be about other products or users' content (app stores,
forums, community answers), so such a name anchors nowhere, as before; a maker whose site is mostly about the one
product is listed (mozilla.org for фаерфокс, openai.com for чатгпт, epicgames.com for фортнайт). A site name of one or
two letters counts only on its known domain (go.dev, mi.com: not go.com or comune.mi.it). It is a list, not a rule: comparing any
Cyrillic word with the site's name by sound took ordinary words for names (код / code.org, правда / pravda.sk, сигнал /
signal.org), and names that are mostly everyday words (опера, хром, зум, свифт, федора, докер) are not on it. Some names
on it are everyday words too, known collisions on the thing's own site: «питон» (the snake: «Сколько живёт питон в
неволе?» keeps python.org), «котлин» (Kotlin Island), «перл» (a pearl), «андроид» (a robot), «флаттер» (flutter),
«нода» (IT slang for a cluster's node), Ukrainian «телеграма» (a telegram). The Russian «телеграмма», «телеграмму», «телеграмме» (a telegram) are not taken for
Telegram; «віндовс» and «тимс» never anchor to a site ("window" and "team" name many sites), they only count as another
name on a platform. On a platform whose
pages are other people's (github.com and *.github.io, wikipedia.org, youtube.com, reddit, medium, wordpress, roblox,
chatgpt, figma, discord, a store, a portal) the platform's name, alone or with a number, is not enough: the question
must name something else there (a name from the list, or a word in Latin letters with a capital such as "Python" or
"iPhone", but not a generic one such as "HD", "PDF", "Online", "MP3", "Full HD", "1080p", "4K" or "4К"), in the
page's title: a video's description and a forum signature carry the same lines on every page ("Join my Discord", "Our
Telegram channel", "Watch on Android"), so a name only in the body does not count. Nor does the name of a platform or
messenger (discord, telegram, twitch, instagram...; not a maker of many products such as Google or Apple: "Google Drive"
in a video's title is its subject), nor a product of the platform the page is on (YouTube Shorts, Music, Premium;
Instagram Reels; GitHub Copilot, Actions; Discord Nitro): users' pages have them in their titles for being there
("Funny cat #shorts", "Nitro giveaway"). That holds for a platform's pages only, even when the title is about both (known limit: a
two-platform question such as "How to connect YouTube to Discord" or the source of Telegram on GitHub is dropped on a
platform page; HEAD dropped them too, and an exception for them was removed after three reviews each found a bypass);
on a forum of another site (discuss.python.org: "Telegram bot with asyncio") a messenger counts. This replaced word lists of boilerplate after seven reviews each found
another one. The platform's own pages about
itself are exempt (docs.github.com, desktop.github.com, cli.github.com, help.steampowered.com, Wikipedia's "Help:" / "Справка:" / "Довідка:" pages, a
short list of YouTube's own paths such as /premium; the download, release notes, changelog, pricing and plan pages
of Discord, Figma, Spotify, Roblox and ChatGPT, such as discord.com/download, discord.com/nitro, spotify.com/us/premium),
except for a company with many products (google, microsoft, apple,
amazon, yandex) and the subdomains of a platform whose users name their own (medium, wordpress, substack, weebly).
The forums and mailing lists of the thing's own site count like a platform's pages, also under a subdomain such as
support (discuss.python.org, mail.python.org, lore.kernel.org, forums.developer.nvidia.com, community.intel.com/t5/…,
support.discord.com/hc/…/community/posts/…, support.mozilla.org/…/questions/…); a project's announcement list
is its release news, not a forum (lists.debian.org/debian-announce, mail.python.org/…/python-announce-list). Generic
words are not looked for on the thing's own site either («Как скачать питон на PC?» keeps python.org/downloads).
Wikipedia's project pages ("Wikipedia:", "WP:", "Википедия:" in any language: help desks, noticeboards, the Signpost,
WikiProjects) count like its articles, by another name of the question. Known limits: a name in the plural is not matched («питоны»: the plural is where a
name meets the everyday word), and on a thing's own site users' pages other than its forums and mailing lists count
like the rest (hub.docker.com/r/someone/…, another game's page on store.epicgames.com that mentions Fortnite), as for
a name in Latin letters. The question's other names are looked for on the thing's own site as the question writes
them, the general rule for a second name: «Как установить питон на Mac?» needs "Mac" on python.org/downloads/macos/,
whose page writes "macOS". Without a translation, other English pages for such a
question are still skipped as off-topic, and katakana names (パイソン) are not matched to Latin ones. Passages leave out repeated paragraphs and the
blocks that were mostly links in the page's HTML (tag lists, "More on this story" teaser cards), so the `max_chars`
budget goes to the article text.

Run it with `python -m fresh_web.bench` (all three sets, per-language and per-hard-case tables; `--set held-out` or
`--set probes` for one set, `-v` lists every miss, `--json` for scripts). It takes well under a second and needs no
network; a unit test fails if any number of any set drops below its floor (exactly one more miss than now).

