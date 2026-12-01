"""The search region a query should be asked in, read from the query itself.

Used only when no region is configured (FRESH_WEB_REGION unset or ``auto``). The detection is deliberately
conservative, because a wrong region costs more than no region (DuckDuckGo and Bing then favour pages of the wrong
country):

- a non-Latin script must be the clear majority of the query's letters, or have words only its speakers write
  (Japanese or Korean particles and endings, Chinese function characters, Cyrillic function words: "Как настроить
  nginx reverse proxy"; a katakana or hangul name next to English is not enough); an
  English frame ("Who is Зеленский", "What does 東京 mean") keeps the default;
- within a script, only letters or words one language owns decide (Ukrainian ї є ґ or "що", Japanese-only kanji,
  Chinese function characters); Han-only text without them ("東京", "宮崎駿") is not sure;
- a Latin-script query needs its language's own function words and a clear lead over every other language
  (``_latin_language``); words several languages share ("que", "por") are never one language's own evidence, and
  English words about a phrase ("meaning", "lyrics", "speech") veto the switch.

Every check is one regular-expression pass or one pass over the words, so the cost is linear in the query.
"""

from __future__ import annotations

import re
import threading
from typing import Dict, Optional, Tuple

from .wikipedia import _SCRIPTS

# Language -> the locale both engines are asked in (DuckDuckGo kl via ddg_region, Bing mkt/setlang/cc).
# Portuguese goes to Brazil (about four in five speakers); Spanish to Spain (the engines' "es" market); Arabic to
# the region DuckDuckGo calls "Arabia" (xa-ar). Languages without a DuckDuckGo region (Persian, Hindi, Serbian,
# Belarusian, Kazakh...) are not listed: they keep the default.
REGION_OF: Dict[str, str] = {
    "ru": "ru-RU", "uk": "uk-UA", "bg": "bg-BG", "ja": "ja-JP", "ko": "ko-KR", "zh": "zh-CN", "zh-tw": "zh-TW",
    "ar": "ar-SA", "he": "he-IL", "el": "el-GR", "th": "th-TH",
    "de": "de-DE", "fr": "fr-FR", "es": "es-ES", "pt": "pt-BR", "it": "it-IT", "pl": "pl-PL", "tr": "tr-TR",
}

_LATIN = re.compile("[A-Za-z\u00c0-\u024f]")
_WORD = re.compile(r"[^\W\d_]+")
_LATIN_WORD = re.compile("[A-Za-z\u00c0-\u024f][A-Za-z\u00c0-\u024f'\u2019]*")
# A Latin-script name worth a second, default-region request: three letters at least ("Python", "Node.js"), outside
# operators and addresses typed into the query ("site:x.com", "https://...", "www.x.com").
_OPERATOR_MARKS = ("site:", "://", "www.")
_NAME = re.compile(r"(?<![A-Za-z])[A-Za-z]{3,}")
# CJK characters carry about as much as two Latin letters ("東京" ~ "Tokyo").
_DENSE = frozenset({"kana", "hangul", "han"})

# English words that frame a query about something foreign: two function words ("Who is Зеленский"), or one word
# about a phrase ("Je ne sais quoi meaning", "Ich bin ein Berliner speech"). Words that are also function words of
# the Latin languages detected here ("a", "in", "do", "to", "was", "die", "by") are not listed.
_EN_FUNCTION = frozenset("the of what who whom whose how does did is are were which where when why with from about "
                         "this that and its it's".split())
_EN_PHRASE = frozenset("meaning means mean lyrics song speech quote quotes translate translation translated pronounce "
                       "pronunciation definition define origin etymology english meme phrase saying idiom".split())

# Cyrillic: letters that only Ukrainian / only Russian has, and letters of Cyrillic languages without a region here
# (Belarusian ў, Serbian and Macedonian ј љ њ ђ ћ џ ѓ ќ ѕ, Kazakh, Tatar, Tajik, Chuvash...): those keep the default.
_UK_LETTERS = frozenset("їєґ")  # і alone is Belarusian as well
_RU_LETTERS = frozenset("ыэё")
_OTHER_CYRILLIC = re.compile("[ўјљњђћџѓќѕәғқңөұүһҳӣӯҷӑӗҫӳҡҙӊӧӱ]", re.IGNORECASE)
# Common words one of them has and the other does not (Ukrainian "що", "хто", "чи"; Russian "что", "кто", "это").
_UK_WORDS = frozenset("що хто чи або але щоб чому має мають скільки коли де як це цей ця ці яка який яке які від "
                      "зараз сьогодні з".split())
_RU_WORDS = frozenset("что кто это как где или чтобы почему сколько когда есть какой какая какое какие сейчас "
                      "сегодня".split())
_BE_WORDS = frozenset("гэта што дзе калі чаму колькі беларусь беларусі беларускі беларуская беларускай".split())
# Bulgarian: its own question words, and ъ as a vowel (Russian writes ъ only before е ё ю я).
_BG_WORDS = frozenset("какво какъв каква какви къде защо колко който която което които със във".split())
_BG_HARD_SIGN = re.compile("ъ(?![еёюя])")

# Han without kana: Japanese-only character forms (shinjitai and kokuji); Traditional-only and Simplified-only forms
# that Japanese does not use; Chinese function characters (的 是 了 吗 ...), which a Japanese query would write in
# kana. Characters that Japanese shares with one of the Chinese standards are left out.
_JA_KANJI = frozenset("気円駅広図楽読売県単戦鉄営歳済浜桜辺険験拡払渋戻込畑峠働辻匂枠栃塩発変様関実経総権価両続転"
                      "応対帰観薬処拠庁労弾黒駆説")
_TRAD_ONLY = frozenset("這們會國為說來對學與發經點關實體區變應廣灣臺嗎麼價氣讀賣圖樂戰鐵歲邊處縣萬專燒錢聽歡雞號腦讓"
                       "雙從")
_SIMP_ONLY = frozenset("这们么吗为说时个对发经动开关实变认应广东车长门间问题进现书电网价气读卖图乐战铁岁边处华业务"
                       "员产无红烧节线鱼马鸟龙见贝乌风飞钱听欢鸡脑让从")
_ZH_FUNCTION = frozenset("的是了吗嗎呢么麼哪谁誰吧什怎几幾")


def _script_counts(text: str) -> Dict[str, int]:
    counts = {name: len(pattern.findall(text)) for name, pattern, _, _ in _SCRIPTS}
    if counts["kana"]:  # Japanese mixes kana with Han characters
        counts["kana"] += counts.pop("han")
    return counts


def _han_language(text: str) -> Optional[str]:
    chars = set(text)
    ja, trad, simp = bool(chars & _JA_KANJI), bool(chars & _TRAD_ONLY), bool(chars & _SIMP_ONLY)
    chinese = bool(chars & _ZH_FUNCTION)
    if trad and not (simp or ja):
        return "zh-tw"  # "台灣 天氣"
    if simp or chinese:
        return "zh"  # "北京的人口是多少"
    if ja:
        return "ja"  # "東京 天気": 気 is the Japanese form (Chinese 气 / 氣)
    return None  # "東京", "宮崎駿": Chinese and Japanese write them alike


def _cyrillic_language(text: str) -> Optional[str]:
    low = text.lower()
    if _OTHER_CYRILLIC.search(low):
        return None
    words = _WORD.findall(low)
    letters = set(low)
    uk_words = sum(1 for w in words if w in _UK_WORDS)
    if any(w in _BE_WORDS for w in words) or ("і" in letters and letters & set("ыэ")):
        return None  # Belarusian: і together with ы or э, or one of its words
    if "і" in letters and not (letters & _UK_LETTERS or uk_words or "и" in letters):
        return None  # і without anything else Ukrainian ("Беларусь Мінск"): Belarusian writes no и
    uk = 2 * len(letters & _UK_LETTERS) + ("і" in letters) + 2 * uk_words
    ru = len(letters & _RU_LETTERS) + 2 * sum(1 for w in words if w in _RU_WORDS)
    bg = 2 * sum(1 for w in words if w in _BG_WORDS) + (1 if _BG_HARD_SIGN.search(low) else 0)
    if uk > max(ru, bg):
        return "uk"
    if bg > max(ru, uk):
        return "bg"
    if uk and uk == ru:
        return None  # as much Ukrainian as Russian evidence: not sure
    return "ru"  # Russian is by far the most common Cyrillic query language


def _english_frame(text: str) -> bool:
    words = [w.lower().replace("\u2019", "'") for w in _LATIN_WORD.findall(text)]
    return any(w in _EN_PHRASE for w in words) or sum(1 for w in words if w in _EN_FUNCTION) >= 2


# Latin-script languages. Function words come from research._LANG_OF; the corrections add languages that its lists
# leave out ("por" and "como" are Portuguese too, "mais" French, "ou" Portuguese), so that such a word counts as
# shared, never as one language's own evidence. A few unmistakable words are added as own ("é", "não").
_ALSO = {"por": ("pt",), "como": ("pt",), "mais": ("fr",), "ou": ("pt",), "dos": ("es",), "no": ("es",),
         "ma": ("it",), "e": ("pt", "it")}
_OWN_EXTRA = {"é": "pt", "não": "pt", "você": "pt", "qué": "es", "cómo": "es"}
# Letters few other languages here write: each counts as evidence (at most two). Turkish and Polish words are not
# borrowed by English, so one of their own words plus their letters is enough ("Türkiye nüfusu kaç").
_RARE_LETTERS = {"es": "ñ¿¡", "pt": "ãõ", "fr": "œ", "de": "ß", "tr": "ığş", "pl": "ąęłńśźż"}
_OWN_LETTERS = {"es": "ñ¿¡", "pt": "ãõ", "tr": "çğıöşü", "pl": "ąćęłńóśźż"}


def _latin_language(query: str) -> Optional[str]:
    """The Latin-script language *query* is written in, or None. Each function word of one language is evidence
    for it (2 points, 1 when it is also an English word); a word several languages use gives each half a point and
    is never a language's own evidence ("que", "la", "por"). The winner needs an own word (or its own letters with
    3 points), 2.5 points at least and a lead of 1.5 over the runner-up: "que hora es en madrid" (Spanish or
    French?) and "Por que a Terra gira" (Spanish or Portuguese?) keep the default."""
    from ..research import _LANG_OF, _TOKEN, _normalize_word, _prepare  # imported here: research imports search

    text = _prepare(query)
    score: Dict[str, float] = {}
    own: Dict[str, int] = {}
    for m in _TOKEN.finditer(text):
        if m.lastgroup != "word":
            continue
        w = _normalize_word(m.group())
        langs = {lg: ambiguous for lg, ambiguous in _LANG_OF.get(w, ())}
        for lg in _ALSO.get(w, ()):
            langs.setdefault(lg, False)
        if w in _OWN_EXTRA:
            langs = {_OWN_EXTRA[w]: False}
        if len(langs) == 1:
            (lg, ambiguous), = langs.items()
            score[lg] = score.get(lg, 0.0) + (1.0 if ambiguous else 2.0)
            own[lg] = own.get(lg, 0) + (not ambiguous)
        else:
            for lg in langs:
                score[lg] = score.get(lg, 0.0) + 0.5
    chars = set(text)
    for lg, letters in _RARE_LETTERS.items():
        found = len(chars & set(letters))
        if found:
            score[lg] = score.get(lg, 0.0) + min(found, 2)
    if not score:
        return None
    ranked = sorted(score.items(), key=lambda item: item[1], reverse=True)
    lang, best = ranked[0]
    runner_up = ranked[1][1] if len(ranked) > 1 else 0.0
    if best - runner_up < 1.5:
        return None
    letters = bool(chars & set(_OWN_LETTERS.get(lang, "")))
    if own.get(lang) and (best >= 2.5 or letters):
        return lang
    return lang if letters and best >= 3 else None


# Grammar that only a speaker writes, as opposed to a name in its own script next to its Latin spelling ("Uniqlo
# ユニクロ", "Samsung 삼성"): a Japanese particle between non-kana characters ("16の値段"), okurigana after a kanji
# ("使い方"), polite endings; Korean case particles and verb endings glued to a word, and question words.
_JA_GRAMMAR = re.compile("(?<=[^\u3040-\u309f\\s])[のをはがでにへとも](?=[^\u3040-\u309f\\s])"
                         "|[\u4e00-\u9fff\u3005][\u3041-\u3096]|です|ます|ください")
_KO_GRAMMAR = re.compile("[\uac00-\ud7a3](?:은|는|을|를|에서|에게|으로|이란|란|하는|하기|하나요|나요|까요|니까|습니다|"
                         "합니다|인가요|해요|세요)(?![\uac00-\ud7a3])|(?<![\uac00-\ud7a3])(?:방법|뭐|무엇|어떻게|언제|어디|얼마|왜)"
                         "(?![\uac00-\ud7a3])")
# Plain English words: two of them in the Latin part mean an English query that names something ("store hours").
_EN_COMMON = _EN_FUNCTION | frozenset("to in on at for a an by my your new best price prices cost store hours near me "
                                      "vs tickets stock earnings cards album season tour dates review buy".split())
# One of these is enough: an English query about a work whose title is written in its own script ("Yoasobi 夜に駆ける
# chords", "Kimi no Na wa 君の名は streaming").
_EN_MEDIA = frozenset("chords tabs lyrics streaming stream watch download trailer cast episode episodes sheet "
                      "subtitles soundtrack ost".split())


def _own_function_words(query: str, script: str) -> bool:
    """Whether a query mostly in Latin letters still has words of its other script that only a speaker of that
    language writes: Japanese or Korean grammar, Chinese function characters, Cyrillic function words ("Как
    настроить nginx reverse proxy", "React useEffect 使い方", "ChatGPT 是什么"); never when its Latin part reads as
    English (two plain English words: "Pokemon ポケモン cards price")."""
    latin = [w.lower() for w in _LATIN_WORD.findall(query)]
    if sum(1 for w in latin if w in _EN_COMMON) >= 2 or any(w in _EN_MEDIA for w in latin):
        return False
    if script == "kana":
        return bool(_JA_GRAMMAR.search(query))
    if script == "hangul":
        return bool(_KO_GRAMMAR.search(query))
    if script == "han":
        return bool(set(query) & _ZH_FUNCTION)
    if script == "cyrillic":
        return any(w in _cyrillic_function_words() for w in _WORD.findall(query.lower()))
    return False


_CYR_FUNCTION: frozenset = frozenset()
_CYR_LOCK = threading.Lock()


def _cyrillic_function_words() -> frozenset:
    global _CYR_FUNCTION
    if not _CYR_FUNCTION:
        with _CYR_LOCK:  # built once, on first use (research imports the search package, so not at import time)
            if not _CYR_FUNCTION:
                from ..research import STOPWORDS

                words = {w for w in STOPWORDS if re.search("[а-яёіїєґ]", w)}
                words |= _RU_WORDS | _UK_WORDS | _BG_WORDS | set("в во на с со и к от из для по не о об у".split())
                _CYR_FUNCTION = frozenset(words)
    return _CYR_FUNCTION


def _has_name(query: str) -> bool:
    words = [t for t in query.split() if not any(mark in t.lower() for mark in _OPERATOR_MARKS)]
    return bool(_NAME.search(" ".join(words)))


def _leading_script(query: str) -> Tuple[Optional[str], int]:
    """The non-Latin script *query* is written in ("kana", "han", "cyrillic"...): the clear majority of its letters,
    or words of that script only its speakers write; None otherwise. Also the letter count of its most frequent
    non-Latin script."""
    counts = _script_counts(query)
    name, n = max(counts.items(), key=lambda item: item[1])
    latin = len(_LATIN.findall(query))
    weight = n * (2 if name in _DENSE else 1)
    if n >= 2 and (weight > latin or _own_function_words(query, name)):
        return name, n
    return None, n


def query_script(query: str) -> Optional[str]:
    """The non-Latin script *query* is written in, by the rule of ``query_language``, or None for a query in Latin
    script: mostly Latin letters ("Python Москва meetup 2026", "Can Python identifiers contain 東京?") or an English
    frame ("Who is Зеленский"). "Как настроить nginx reverse proxy" is Cyrillic (its function words)."""
    return None if _english_frame(query) else _leading_script(query)[0]


def query_language(query: str) -> Tuple[Optional[str], bool]:
    """The language *query* is written in, when that is certain enough, and whether the query also names
    something in Latin letters (a name such as "Python" in «Какая последняя версия Python»; always False for a
    Latin-script language). ``(None, False)`` means not sure: the caller keeps its default."""
    if _english_frame(query):
        return None, False
    # The clear majority of the letters, or words of that script only its speakers write.
    name, n = _leading_script(query)
    if name:
        if name == "cyrillic":
            lang = _cyrillic_language(query)
        elif name == "han":
            lang = _han_language(query)
        elif name == "arabic":
            # Persian and Urdu letters: no region for those languages.
            lang = None if re.search("[پچژگکیٹڈڑںےہ]", query) else "ar"
        else:
            lang = {"kana": "ja", "hangul": "ko", "hebrew": "he", "greek": "el", "thai": "th"}.get(name)
        if lang is None:
            return None, False
        return lang, _has_name(query)
    if n >= 2:
        return None, False  # Latin letters with as many of another script: neither is sure
    return _latin_language(query), False


def query_regions(query: str, default: str) -> Tuple[str, ...]:
    """The regions to search *query* in, the first one leading: the region of the query's language, plus the
    *default* one when the query also names something in Latin letters (an English library, product or person,
    whose official pages are in English), or only *default* when the language is unknown or is the default's own."""
    lang, mixed = query_language(query)
    region = REGION_OF.get(lang or "")
    if not region or region.split("-")[0].lower() == default.split("-")[0].lower():
        return (default,)
    return (region, default) if mixed else (region,)
