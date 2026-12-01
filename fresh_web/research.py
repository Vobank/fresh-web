"""web_research: search, read the best sources in parallel, extract relevant passages with citations.

No LLM calls: passages are verbatim excerpts ranked with BM25 plus small bonuses.
"""

from __future__ import annotations

import functools
import ipaddress
import math
import unicodedata
import re
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from typing import Dict, FrozenSet, List, Mapping, Optional, Sequence, Set, Tuple
from urllib.parse import unquote, urlsplit

from .domains import DomainScope
from .fetcher import FetchError
from .reader import GOOGLE_NEWS_ARTICLE, Page
from .runtime import Runtime
from .search import SearchOutcome, SearchResult
from .search.locale import query_script
from .urls import canonical, host_of

STOPWORDS = set(
    """a an the and or but if then else of to in on at by for with from into onto about as is are was were be been
    being do does did doing have has had having i you he she it we they me him her us them my your his its our their
    this that these those what which who whom whose when where why how all any both each few more most other some
    such no nor not only own same so than too very can will just should now there here up down out over under again
    further once also vs versus get got latest new news recent recently today current currently please tell me
    explain give find show list best way ways use using""".split()
)
# Question and function words of other languages the tool is asked in ("Какова численность населения
# Токио", "¿Cuál es la población de Tokio?"): left in, they count as topic terms a relevant page may
# not contain, and good sources are dropped as off-topic. Cyrillic and Arabic words cannot be English
# topic words, so they are always dropped.
STOPWORDS |= set(
    """какова каков каково каковы какой какая какое какие каких каким какую сколько стоит стоят стоимость коштує коштують когда где кто что чем
    почему зачем как ли это этот эта эти есть был была было были для или но не на по от до из за при про
    самый самая самое самые последний последняя последнее последние последней новый новая новое новые
    сейчас сегодня текущий текущая расскажи скажи объясни покажи найди пожалуйста какого какому каком
    является являются имеет его её ее их он она оно они мы вы ты так уже ещё еще очень можно нужно чтобы
    также тоже всего такое таке
    яка який яке які якою якого якої яких яким скільки коли хто чому чи це цей ця ці був була було були та
    від або але що як де має мають його її їх він вона вони ми ви вже ще дуже можна треба також теж зараз
    сьогодні із зі найновіша найновіший остання останній розкажи скажіть ласка
    de
    ما ماذا كم متى أين اين كيف هل لماذا من في على هو هي عن إلى الى أي التي الذي هذا هذه""".split()
)
# Latin-script languages: words of the first set cannot be English topic words and are always dropped.
# Words of the second set are also English words or abbreviations ("YAML comment syntax", "best OS for
# programming", "LA weather", "em vs rem", "DES encryption", "von Neumann"), so they are dropped only
# from a text that reads as that language (see _foreign_languages). "São" is one too: it is part of names ("São Paulo").
_LANG_WORDS: Dict[str, Tuple[str, str]] = {
    "es": ("""cuál cuáles cual cuales qué quién quiénes cómo como cuándo cuando dónde donde cuánto cuánta cuántos
           cuántas cuanto cuanta cuantos cuantas quien quienes por una unos unas sus más último última hoy tiene
           tienen está están esta este esto estos estas muy pero también fue  entre""",
           "la los las el del su son con para dime actual es en se hay al lo un mi ser que"),
    "fr": ("""quel quelle quels quelles qui que quoi quand où pourquoi combien sont une ou avec dans cette 
           actuel actuelle dernier dernière aujourd'hui est-ce a-t-il y-a-t-il ils  elles nous vous je  été
           était ses leur leurs""",
           "comment pour des est aux le les du au ce sur la en se et il un ma ne mon sa son mes ont elle ces"),
    "pt": ("""qual quais quem quando onde quantos quantas porque uma nos das atual hoje  têm há está estão
            ao aos pela pelos pelas seu sua seus suas mais isso isto também muito""",
           "os em na nas dos com para quanto quanta da um pelo tem foi que do no são é"),
    "de": ("""welche welcher welches welchen welchem wer wie wo wann warum wieviel wieviele ist sind der das ein
           eine einen einem einer und oder zu für auf bei nach aktuelle aktuellen neueste neuesten heute bitte gibt
           viele viel vielen  nicht ich sie auch noch wird werden wurde wurden kann können über""",
           "im aus die war hat mit des von es den dem"),
    "it": ("""qual quale quali chi cosa che perché quando dove quanti quante quanto quanta come della dello delle
           degli dei nel nella nelle negli sono è stato stata uno una gli ancora oggi ultimo ultima più molto anche
           questo questa questi queste quello quella""",
           "il la le lo ha si di da con per tra fra al del alla un mi ti ci"),
    # Turkish and Polish, also as typed without diacritics ("nasil", "kac", "ktory", "sie").
    "tr": ("""kaç kaçtır kac kactir nedir neresi neresidir nelerdir hangi hangisi nasıl nasil mı mü mıdır midir
           nerede neden için icin ile bir şu daha kadar olan olarak gibi veya""",
           "ne bu en kim mi mu ve da ki zaman"),
    "pl": ("""kto gdzie kiedy czy są ile ilu jaki jaka jakie jakiej jakim który która które którego ktory ktora ktore
           dlaczego się sie oraz czym""",
           "na do po co jak od dla jest ma nie"),
}
# Letters that mark a text as the language ("población", "l'été", "população", "Größe", "perché").
_LANG_LETTERS = {"es": "ñáéíóú¿¡", "fr": "àâçèéêëîïôûùœ", "pt": "ãõçáâêéíóôú", "de": "äöüß", "it": "àèéìòù",
                 "tr": "çğıöşü", "pl": "ąćęłńóśźż"}
_LANG_OF: Dict[str, List[Tuple[str, bool]]] = {}  # word -> [(language, ambiguous)]
for _lang, (_plain, _ambiguous) in _LANG_WORDS.items():
    STOPWORDS.update(_plain.split())
    for _w in _plain.split():
        _LANG_OF.setdefault(_w, []).append((_lang, False))
    for _w in _ambiguous.split():
        _LANG_OF.setdefault(_w, []).append((_lang, True))
# French and Italian elision ("l'Australie", "qu'est-ce", "dell'Italia"): the article is not part of the word.
_ELISION = {"l", "d", "qu", "j", "n", "s", "c", "m", "t", "jusqu", "lorsqu", "puisqu", "dell", "all", "un", "nell",
            "sull", "dall", "quest"}
# Japanese request phrases ("…を教えてください" = "please tell me …"): 教 would otherwise be a topic term.
_JA_REQUEST = re.compile("を?教えて(?:ください|下さい|くれ)?|を?知りたい(?:です)?")
_QUESTION_NUMERIC = re.compile(r"\b(when|latest|recent|new|release[sd]?|version|price|cost|how (many|much)|date|year|number|percent|rate)\b", re.I)
_UNREADABLE_HOSTS = ("youtube.com", "youtu.be", "x.com", "twitter.com", "instagram.com", "facebook.com", "tiktok.com", "linkedin.com")
_QUESTION_NUMERIC_CJK = re.compile(r"多少|几|幾|何人|何年|何時|何回|いつ|いくら|얼마|몇|언제")

# Chinese, Japanese and Korean are written without spaces between words (Korean has spaces, but
# particles stick to the noun), so a whole sentence would be one "word". Runs of each script are
# split into overlapping character bigrams instead, the usual dictionary-free approach; Han runs
# also yield single characters, since many Chinese words are one character long.
_HAN = "々㐀-䶿一-鿿豈-﫿\U00020000-\U0002ffff"
_HIRAGANA = "ぁ-ゖゝ-ゟ"
_KATAKANA = "ァ-ヺー-ヿㇰ-ㇿｦ-ﾟ"
_HANGUL = "ᄀ-ᇿ㄰-㆏가-힯"
_CJK = _HAN + _HIRAGANA + _KATAKANA + _HANGUL
_TOKEN = re.compile(
    rf"(?P<han>[{_HAN}]+)|(?P<kana>[{_HIRAGANA}]+|[{_KATAKANA}]+)|(?P<hangul>[{_HANGUL}]+)"
    rf"|(?P<word>[^\W_{_CJK}](?:[^\W{_CJK}]|[\u0300-\u036f'+#.-])*)",
    re.UNICODE,
)
# Function characters that end a Han word: split the run there instead of bridging them with a bigram.
_HAN_BREAK = set("的是了吗呢吧啊么之何")
_HAN_STOP = _HAN_BREAK | set("我你他她它这那个们都也就而及与或被把从对于在有和不很会能要为以其此该等")
_CJK_STOP = set(
    """什么 多少 怎么 怎样 为什 哪里 哪个 哪些 如何 几个 是否 可以 我们 你们 他们 这个 那个 一个 没有 还是 但是
    因为 所以 如果 就是 已经 です すか ます まし した せん くだ ださ さい てい いる って とい いう とし して こと
    もの ため など から まで より につ つい いて とは には では での への との ので のは のか なに どこ いつ だれ
    どう どの どれ なぜ あり ある なる れる られ する され せる ない なく よう そう これ それ あれ この その あの
    また しか だけ ほど くら らい でし 얼마 무엇 어떻 떻게 언제 어디 누구 입니 니까 니다 습니 합니 있습 있는
    하는 그리""".split()
)
# Korean particles and endings glued to the noun ("서울의" = "of Seoul"); longest first.
_HANGUL_SUFFIXES = ("입니까", "입니다", "인가요", "에서는", "에서", "으로", "에게", "까지", "부터", "한테", "은", "는",
                    "이", "가", "을", "를", "의", "에", "로", "와", "과", "도", "만")

_HIRAGANA_ONLY = re.compile(f"[{_HIRAGANA}]+")
# Letters glued to a dotted version number: the name and the version, as a page writes them apart.
_GLUED_VERSION = re.compile(r"([^\W\d_]+)-?(\d+(?:\.\d+)+)")  # also "gpt-4.5", as "gpt4.5" and "GPT 4.5"
# Full-width ASCII ("Ｐｙｔｈｏｎ３．１４", common in Japanese and Chinese text) read as ASCII.
_FULLWIDTH = {c: c - 0xFEE0 for c in range(0xFF01, 0xFF5F)}
_CYRILLIC = re.compile("[а-яёіїєґ]")

READ_DEADLINE = 40.0


def _bigrams(run: str, out: List[str]) -> None:
    for i in range(len(run) - 1):
        gram = run[i:i + 2]
        if gram not in _CJK_STOP:
            out.append(gram)


# A Han run is cut at function characters and function words (多少 "how many" must not leave 多 and 少
# behind as if they were topic words), then each piece yields its characters and bigrams.
_HAN_SPLIT = re.compile("|".join(sorted((w for w in _CJK_STOP if re.fullmatch(f"[{_HAN}]+", w)), key=len, reverse=True))
                        + "|[" + "".join(sorted(_HAN_BREAK)) + "]")


def _han_tokens(run: str, out: List[str]) -> None:
    for part in _HAN_SPLIT.split(run):
        for i, c in enumerate(part):
            if c not in _HAN_STOP:
                out.append(c)
            if i + 1 < len(part):
                out.append(part[i:i + 2])


def _prepare(text: str) -> str:
    """Lower-cased text with plain apostrophes, composed letters and Turkish İ as a plain i."""
    if "’" in text or "ʼ" in text:  # typographic apostrophes: "Tokyo’s", "l’Australie"
        text = text.replace("’", "'").replace("ʼ", "'")
    if "‐" in text or "‑" in text:  # typographic and non-breaking hyphens: "GPT‑5", "Wi‑Fi"
        text = text.replace("‐", "-").replace("‑", "-")
    if text.isascii():
        return text.lower()
    # Decomposed input ("Ju\u0308rgen") is composed first. Turkish dotted capital I lowers to "i" plus a
    # combining dot, which would split "İstanbul" in two: it becomes a plain "i".
    text = unicodedata.normalize("NFC", text).replace("İ", "i").translate(_FULLWIDTH)
    return text.lower().replace("i\u0307", "i")


def question_language(text: str) -> Optional[str]:
    """The Latin-script language other than English that *text* reads as ("¿Cuál es la capital de
    Australia?" → "es", "Ile mieszkańców ma Wrocław?" → "pl"), or None: one of fr es pt de it tr pl."""
    text = _prepare(text)
    plain: Dict[str, int] = {}
    ambiguous: Dict[str, int] = {}
    for m in _TOKEN.finditer(text):
        if m.lastgroup == "word":
            for lang, amb in _LANG_OF.get(_normalize_word(m.group()), ()):
                counts = ambiguous if amb else plain
                counts[lang] = counts.get(lang, 0) + 1
    found = _foreign_languages(text, plain, ambiguous)
    if not found:
        return None
    # Words several languages share ("que", "da", "ile"): the language with the most evidence wins.
    return max(sorted(found), key=lambda lang: 2 * plain.get(lang, 0) + ambiguous.get(lang, 0)
               + 2 * sum(1 for c in set(text) if c in _LANG_LETTERS[lang]))


def tokenize(text: str, query: bool = False) -> List[str]:
    """Topic terms of *text*. With *query* (the user's question), a foreign function word that is also
    an English word ("es", "la", "comment") is dropped when the question reads as that language. Pages
    and titles keep such words: dropping them there too made short questions ("Que es Kubernetes") miss
    pages long enough to be recognised as Spanish.
    """
    out: List[str] = []
    if "教" in text or "知" in text:
        text = _JA_REQUEST.sub(" ", text)
    text = _prepare(text)
    plain: Dict[str, int] = {}  # language -> how many of its always-dropped words the text has
    ambiguous: Dict[str, int] = {}
    held: List[Tuple[int, str]] = []  # (position in out, word) of words that are stopwords only in some languages
    for m in _TOKEN.finditer(text):
        kind = m.lastgroup
        raw = m.group()
        if kind == "han":
            _han_tokens(raw, out)
            continue
        if kind == "kana":
            _bigrams(raw, out)
            continue
        if kind == "hangul":
            for suffix in _HANGUL_SUFFIXES:
                if raw.endswith(suffix) and len(raw) - len(suffix) >= 2:
                    raw = raw[:-len(suffix)]
                    break
            _bigrams(raw, out)
            continue
        w = _normalize_word(raw)
        glued = _GLUED_VERSION.fullmatch(w) if "." in w else None
        if glued:  # "python3.14" is "Python 3.14", "v2.1" is "2.1"
            name, version = glued.groups()
            if len(name) >= 2 and name not in STOPWORDS:
                out.append(_stem(_fold(name)))
            out.append(version)
            continue
        langs = _LANG_OF.get(w)
        if langs:
            for lang, amb in langs:
                counts = ambiguous if amb else plain
                counts[lang] = counts.get(lang, 0) + 1
        if len(w) < 2 or w in STOPWORDS:
            continue
        if langs:
            held.append((len(out), w))
        out.append(_stem(_fold(w)))
    if held and query:
        foreign = _foreign_languages(text, plain, ambiguous)
        drop = {i for i, w in held if any(amb and lang in foreign for lang, amb in _LANG_OF[w])}
        if drop:
            out = [t for i, t in enumerate(out) if i not in drop]
    return out


def optional_words(question: str) -> List[str]:
    """The words of *question*, as written, that are not topic terms: stopwords and the question and
    function words of the language it reads as ("what", "is", "the", "¿Cuál", "es", "la"). Search APIs
    that require every word (Algolia) are told these are optional. Empty when no topic term is left.
    Short words that are dropped only for being short stay required: "C" in "C vs Rust", "7" in
    "Windows 7 end of life"."""
    kept = set(tokenize(question, query=True))
    if not kept:
        return []
    out: List[str] = []
    for chunk in question.split():
        word = re.sub(r"^\W+|\W+$", "", chunk)
        if not word or "," in word or word in out or set(tokenize(chunk)) & kept:
            continue
        w = _normalize_word(_prepare(word))
        if w in STOPWORDS or w in _LANG_OF:
            out.append(word)
    return out


def _foreign_languages(text: str, plain: Dict[str, int], ambiguous: Dict[str, int]) -> Set[str]:
    """Languages the (lower-cased) text reads as: two of the language's unambiguous function words
    ("cuántos … tiene", "wie viele"), or one together with the language's letters in another word ("quem" +
    "eleição") or with one of its ambiguous words ("quantos … tem"); "¿" or "¡" alone marks Spanish."""
    found = {"es"} if ("¿" in text or "¡" in text) else set()
    words: Optional[List[Tuple[str, Set[str]]]] = None
    for lang in set(plain) | set(ambiguous):
        n, a = plain.get(lang, 0), ambiguous.get(lang, 0)
        letters = False
        if any(c in text for c in _LANG_LETTERS[lang]):
            # The letters count only outside the language's own function words: an English question
            # with one accented foreign word ("Who composed Für Elise", "Deutschland über alles") is
            # not German, while "Quem ganhou a eleição" still reads as Portuguese.
            if words is None:
                words = [(w, {lg for lg, _ in _LANG_OF.get(w, ())})
                         for w in (_normalize_word(m.group()) for m in _TOKEN.finditer(text) if m.lastgroup == "word")]
            letters = any(lang not in langs and any(c in w for c in _LANG_LETTERS[lang]) for w, langs in words)
        if n >= 2 or (n >= 1 and (n + a >= 2 or letters)) or (a >= 2 and letters):
            found.add(lang)
    return found


_AR_PREFIX = ("وال", "بال", "فال", "كال", "لل", "ال")
_AR_NORM = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ة": "ه", "ى": "ي"})


# Latin letters that NFKD does not decompose into a base letter and a mark.
_LATIN_FOLD = {"\u00df": "ss", "\u0142": "l", "\u00f8": "o", "\u0111": "d", "\u00f0": "d", "\u00e6": "ae", "\u0153": "oe", "\u0127": "h", "\u0131": "i",
               "\u00fe": "th", "\u0167": "t", "\u0140": "l", "\u0138": "k", "\u014b": "n", "\u01e5": "g", "\u0180": "b", "\u0268": "i"}


def _fold_latin(c: str) -> str:
    folded = _LATIN_FOLD.get(c)
    if folded is None:
        folded = "".join(x for x in unicodedata.normalize("NFKD", c) if not unicodedata.combining(x))
        _LATIN_FOLD[c] = folded
    return folded


def _fold(w: str) -> str:
    """Matching form of a word: Latin and Greek letters lose their diacritics ("\u0142\u00f3d\u017a" \u2192 "lodz", "h\u00e0 n\u1ed9i" \u2192
    "ha noi", "troms\u00f8" \u2192 "tromso", "\u0131\u015f\u0131k" \u2192 "isik", "\u03b1\u03b8\u03ae\u03bd\u03b1" \u2192 "\u03b1\u03b8\u03b7\u03bd\u03b1"), Cyrillic \u0451 is \u0435 ("\u0445\u0440\u0443\u0449\u0451\u0432" \u2192
    "\u0445\u0440\u0443\u0449\u0435\u0432"; \u0439 stays \u0439), Arabic letter variants and the article are normalised."""
    if w.isascii():
        return w
    if "\u0600" <= w[0] <= "\u06ff":
        w = w.translate(_AR_NORM)
        for pre in _AR_PREFIX:
            if w.startswith(pre) and len(w) - len(pre) >= 3:
                return w[len(pre):]
        return w
    if "\u0451" in w:
        w = w.replace("\u0451", "\u0435")
    out = []
    for c in w:
        # Latin-1 Supplement, Latin Extended-A/B, combining marks, Greek (tonos), Latin Extended Additional
        # (Vietnamese), Greek Extended, Latin ligatures ("\ufb01").
        if "\u00c0" <= c <= "\u03ff" or "\u1e00" <= c <= "\u1fff" or "\ufb00" <= c <= "\ufb06":
            c = _fold_latin(c)
        out.append(c)
    return "".join(out)


# Turkish case and copula suffixes written after an apostrophe on proper names ("İstanbul'un",
# "Ankara'nın", "Türkiye'de", "İzmir'den", "Ankara'dır").
_TR_SUFFIXES = set(
    """u ü ı i un ün ın in nun nün nın nin yu yü yı yi a e ya ye na ne da de ta te nda nde dan den tan ten ndan
    nden la le yla yle dır dir dur dür tır tir tur tür deki daki teki taki ndaki ndeki lar ler ları leri dı di""".split()
)


def _normalize_word(raw: str) -> str:
    """Drop an English possessive ("python's" → "python", "users'" → "users"), a French or Italian
    elided article ("l'australie" → "australie", "qu'est-ce" → "est-ce") and a Turkish suffix after an
    apostrophe ("istanbul'un" → "istanbul"); trim edge punctuation."""
    w = raw
    if "'" in w:
        if w.endswith("'s"):
            w = w[:-2]
        head, _, tail = w.partition("'")
        if tail and head in _ELISION:
            w = tail
        elif len(head) >= 2 and tail in _TR_SUFFIXES:
            w = head
    return w.strip(".'-")


def _stem(w: str) -> str:
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        return w[:-1]
    return w


def _key_terms(terms: List[str], question: str = "") -> List[str]:
    """The question's distinct terms for coverage: a single Han character inside one of the question's
    bigrams adds nothing (北京 already stands for 北 and 京) and would make unrelated pages look on-topic."""
    distinct = list(dict.fromkeys(terms))
    inside = {c for t in distinct if len(t) > 1 and t[0] > "　" for c in t}
    out = [t for t in distinct if not (len(t) == 1 and t in inside)]
    # Hiragana-only bigrams are mostly particles and endings bridged together (東京は|どこ → "はど",
    # の|く → "のく", いくら → "いく"): they are not topic words. Kept only when nothing else is left.
    content = [t for t in out if not _HIRAGANA_ONLY.fullmatch(t)] or out
    # Words that frame the question rather than name its topic ("in which year", "in the 2024-25 season",
    # "para qué se usa") also occur on pages about anything else: "İstanbul'da kiralar bu yıl" matched
    # "Istanbul hangi yıl fethedildi" on them. Dropped while two terms are left.
    frame = _frame_words(question)
    if frame:
        # The question's names are picked first and are never frame words: "USA" in "la población de USA"
        # is not Spanish "usa" (uses).
        names = _name_terms(question, content, acronyms_only=question_language(question) == "de")
        specific = [t for t in content if t not in frame or t in names]
        if len(specific) >= 2:
            content = specific
        else:
            # A frame verb goes even when one term is left (review #29): "¿Para qué sirve el ibuprofeno?", "What is
            # Kubernetes used for?" ask about ibuprofen and Kubernetes. A time unit stays: "leap year" is a topic.
            specific = [t for t in content if t not in frame or t not in _FRAME_VERBS or t in names]
            if specific:
                content = specific
    # German writes every noun with a capital: a lower-case word right after the question word is a verb or
    # an adjective that frames the question ("Wie hoch ist …", "Was verdient ein …", "Wie alt ist …"). Only in a
    # question that reads as German: "Was oxygen discovered …" is English, "oxygen" its topic.
    german = _DE_FRAME.match(question)
    if german and question_language(question) == "de":  # English "Was oxygen discovered …" stays
        frame = set(tokenize(german.group(3)))
        specific = [t for t in content if t not in frame]
        if len(specific) >= 2:
            content = specific
    # "How does X work?" - the verb is part of the question, not of the topic: a page about X rarely says
    # "works". Dropped when the subject is left ("Wie funktioniert die Wärmepumpe?" → wärmepumpe).
    cjk = _HOW_IT_WORKS_CJK.search(question)
    if cjk:  # "量子计算机是如何工作的", "블록체인은 어떻게 작동하나요?": the verb with its ending, as bigrams
        verb = set(tokenize(cjk.group(cjk.lastindex)))
        topic = [t for t in content if t not in verb]
        return topic or content
    if not _HOW_QUESTION.search(question):
        return content  # "remote work statistics": here the word is the topic
    topic = [t for t in content if t not in _HOW_IT_WORKS]
    return topic or content


_HOW_QUESTION = re.compile(r"(?i)(?<!\w)(?:how|wie|c[oó]mo|comment|come|jak|nasıl|nasil|как|як|كيف)(?!\w)")
# Folded forms (see _fold) of "work"-type verbs in the supported languages.
_HOW_IT_WORKS = frozenset("""work functioning funktioniert funktionieren funktioniere funciona funcionan funcione
    fonctionne fonctionnent funziona funzionano dziala dzialaja calisir calisiyor работает работают работает
    работать працює працюють تعمل يعمل""".split())
# Chinese and Korean: the how-word directly before the work verb at the end of the question, so that
# "如何找工作" (how to find a job) keeps its topic.
_HOW_IT_WORKS_CJK = re.compile(r"(?:如何|怎么|怎样|怎麼|怎樣)((?:工作|运作|運作|运行|運行)的?)[吗嗎呢]?[？?。!！\s]*$"
                               r"|어떻게\s*((?:작동|동작|작용)(?:하나요|합니까|하나|해요|하는가|할까요|하죠)?)[？?.!\s]*$")
_DE_FRAME = re.compile(r"^\W*(?:(?i:(wie|wer|wo|wann|warum|wieso|weshalb|woher|wohin|wozu))|(?i:(was)))"
                       r"\s+([a-zäöüß][a-zäöüß-]*)(?!\S*')\b")
# Folded and stemmed forms (see tokenize) of time units a question is framed in and of "used for",
# "what does it mean" type verbs. Each Latin-script language's words frame only a question in that
# language: Spanish "usa" is the USA in English, Italian "serve" is English "serve". Cyrillic ones always.
_FRAME_WORDS: Dict[Optional[str], frozenset] = {lang: frozenset(words.split()) for lang, words in {
    None: "год году года рік року році сезон используется означает використовується означає",
    "en": "year season",
    "es": "ano anos temporada usa usan sirve significa",
    "pt": "ano anos temporada usa serve significa",
    "fr": "annee saison sert signifie",
    "de": "jahr jahre jahres saison verwendet bedeutet",
    "it": "anno stagione serve servono significa",
    "tr": "yil yili yilinda sezon yarar",
    "pl": "rok roku sezon sluzy oznacza",
}.items()}
# English "used", "matter" and "mean" are no frame words: they are as often the topic ("used cars", "dark
# matter", "the mean in Excel"). Only a question that ends in "used for" ("What is Kubernetes used for?") is framed.
_EN_USED_FOR = re.compile(r"(?i)\bused\s+for\W*$")
# The frame words that are verbs ("sirve", "означает", "used" in "used for"), not time units ("year", "temporada").
_FRAME_VERBS = frozenset("""используется означает використовується означає usa usan sirve significa serve sert signifie
    verwendet bedeutet servono yarar sluzy oznacza used""".split())


def _frame_words(question: str) -> Set[str]:
    """The frame words that apply to *question*: those of the language it reads as - recognised by
    question_language, or, for a question too short for that, by one of the language's own function words
    ("hangi", "cosa") or two shared ones ("para que") - English ones and the Cyrillic ones."""
    words = set(_FRAME_WORDS[None]) | _FRAME_WORDS["en"]
    if _EN_USED_FOR.search(question):
        words.add("used")
    for lg in _question_languages(question):
        words |= _FRAME_WORDS.get(lg, frozenset())
    return words


def _question_languages(question: str) -> Set[str]:
    """The language *question* reads as (question_language), or, for a question too short for that, the
    languages one of whose own function words ("hangi", "cosa") or two shared ones ("para que") it has."""
    lang = question_language(question)
    if lang:
        return {lang}
    plain: Dict[str, int] = {}
    ambiguous: Dict[str, int] = {}
    for m in _TOKEN.finditer(_prepare(question)):
        if m.lastgroup == "word":
            for lg, amb in _LANG_OF.get(_normalize_word(m.group()), ()):
                counts = ambiguous if amb else plain
                counts[lg] = counts.get(lg, 0) + 1
    return {lg for lg in set(plain) | set(ambiguous) if plain.get(lg, 0) >= 1 or ambiguous.get(lg, 0) >= 2}


def drop_boilerplate(text: str, nav_blocks: Sequence[str] = ()) -> str:
    """*text* without what is not part of the article: a paragraph repeated word for word (a "Key events" list shown
    twice), and the paragraphs of *nav_blocks*, the blocks the HTML extraction found to be mostly links (tag lists,
    "More on this story" teasers; see extract._Renderer._link_block). Text shape alone cannot tell such a list from
    a short list of the article's own (ingredients, "See also", a changelog's "Fixed"), so text without HTML (a PDF,
    plain text) only loses repeated paragraphs and a heading left empty at the very end. When the blocks of links
    are more than _NAV_SHARE of the text (a page that is mostly lists of links: an index, a list of languages), only
    those at the start and at the end of the page go. The page is never emptied. Code blocks are left as they are."""
    nav = {" ".join(p.split()) for block in nav_blocks for p in re.split(r"\n\s*\n", block)} - {""}
    seen: Set[str] = set()
    paragraphs: List[Tuple[str, str]] = []  # (paragraph, "keep" | "repeat" | "nav")
    fenced = False
    for para in re.split(r"\n\s*\n", text):
        fences = sum(1 for line in para.splitlines() if line.lstrip().startswith(("```", "~~~")))
        code = fenced or fences > 0
        fenced = fenced != (fences % 2 == 1)
        key = " ".join(para.split())
        kind = "keep"
        if not code and key:
            if key in nav:
                kind = "nav"
            elif len(key) >= 40 and key in seen:
                kind = "repeat"
            seen.add(key)
        paragraphs.append((para, kind))
    if sum(len(p) for p, kind in paragraphs if kind == "nav") > _NAV_SHARE * len(text):
        kept_at = [i for i, (_, kind) in enumerate(paragraphs) if kind == "keep"]
        first, last = (kept_at[0], kept_at[-1]) if kept_at else (len(paragraphs), -1)
        paragraphs = [(p, "keep" if kind == "nav" and first < i < last else kind) for i, (p, kind) in enumerate(paragraphs)]
    kept = [p for p, kind in paragraphs if kind == "keep"]
    while kept and re.fullmatch(r"#{1,6} [^\n]*", kept[-1].strip()):
        kept.pop()  # a heading left with nothing under it ("## Most viewed" over a list filled in by script)
    return "\n\n".join(kept) if any(p.strip() for p in kept) else text


# Above this share of a page's text, blocks of links are the page's content (see drop_boilerplate).
_NAV_SHARE = 0.35


def split_passages(text: str, target: int = 650, hard_max: int = 1100) -> List[str]:
    """Split Markdown into passages of roughly *target* chars along paragraph/sentence boundaries."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    passages: List[str] = []
    buf = ""
    for para in paragraphs:
        if para.startswith(("```", "~~~")) and len(para) > hard_max:
            para = para[:hard_max] + "\n…"
        if len(para) > hard_max:
            if buf:
                passages.append(buf)
                buf = ""
            sentences = re.split(r"(?<=[.!?])\s+", para)
            chunk = ""
            for s in sentences:
                if chunk and len(chunk) + len(s) > target:
                    passages.append(chunk.strip())
                    chunk = ""
                chunk += (" " if chunk else "") + s
                while len(chunk) > hard_max:
                    passages.append(chunk[:hard_max].strip())
                    chunk = chunk[hard_max:]
            if chunk.strip():
                passages.append(chunk.strip())
            continue
        if buf and len(buf) + len(para) > target:
            passages.append(buf)
            buf = ""
        # Keep a heading attached to the paragraph that follows it.
        buf = f"{buf}\n\n{para}" if buf else para
    if buf:
        if len(buf) <= 30 and passages and len(passages[-1]) < hard_max:
            passages[-1] += "\n\n" + buf  # don't lose a short closing paragraph
        else:
            passages.append(buf)
    return [p for p in passages if len(p) > 30 or p.startswith("#")]


@dataclass
class SourcePassages:
    index: int
    result: SearchResult
    page: Page
    passages: List[Tuple[int, float, str]] = field(default_factory=list)  # (position, score, text)


class BM25:
    def __init__(self, docs: Sequence[List[str]], k1: float = 1.2, b: float = 0.75) -> None:
        self.k1, self.b = k1, b
        self.n = len(docs)
        self.avgdl = (sum(len(d) for d in docs) / self.n) if self.n else 0.0
        self.df: Dict[str, int] = {}
        for d in docs:
            for term in set(d):
                self.df[term] = self.df.get(term, 0) + 1

    def score(self, query: Sequence[str], doc: List[str]) -> float:
        if not doc or not self.n:
            return 0.0
        tf: Dict[str, int] = {}
        for t in doc:
            tf[t] = tf.get(t, 0) + 1
        s = 0.0
        for term in set(query):
            f = tf.get(term)
            if not f:
                continue
            idf = math.log(1 + (self.n - self.df.get(term, 0) + 0.5) / (self.df.get(term, 0) + 0.5))
            s += idf * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * len(doc) / (self.avgdl or 1)))
        return s


def score_passages(question: str, sources: List[SourcePassages], raw: Dict[int, List[str]]) -> None:
    q_terms = tokenize(question, query=True)
    q_bigrams = set(zip(q_terms, q_terms[1:]))
    wants_numbers = bool(_QUESTION_NUMERIC.search(question) or _QUESTION_NUMERIC_CJK.search(question))
    all_docs: List[List[str]] = []
    tokens: Dict[Tuple[int, int], List[str]] = {}
    for src in sources:
        for pos, passage in enumerate(raw[src.index]):
            toks = tokenize(passage)
            tokens[(src.index, pos)] = toks
            all_docs.append(toks)
    bm25 = BM25(all_docs)
    # On a page in another script on the site of a thing the question names in Cyrillic (python.org for "последняя
    # версия питона", see topic_coverage), the passages with the name as the page writes it ("python") are the ones
    # about the question: the question's own words cannot be there.
    key_terms = _key_terms(q_terms, question)
    groups = _term_groups(question, key_terms)
    anchors, scripts = _anchor_groups(question, groups)
    cyrillic = _cyrillic_names(groups) if "cyrillic" in scripts else {}
    latin_names = _latin_names(question, key_terms) if cyrillic else _NO_NAMES
    dates = _date_years(question) if cyrillic else set()
    for src in sources:
        query = q_terms
        title_text = src.page.title or src.result.title or ""
        parts = [set(tokenize(title_text))] + [set(tokens[(src.index, pos)]) for pos in range(len(raw[src.index]))]
        if cyrillic and _other_script(scripts, parts):
            named = _named_site(groups, anchors, cyrillic, src.page.final_url or src.result.url, latin_names,
                                title_text, dates, set().union(*parts))
            if named:
                query = q_terms + [cyrillic[i][0] for i in named[0] + named[2] if i in cyrillic]
        for pos, passage in enumerate(raw[src.index]):
            toks = tokens[(src.index, pos)]
            s = bm25.score(query, toks)
            if s > 0:
                bigrams = set(zip(toks, toks[1:]))
                s += 0.6 * len(q_bigrams & bigrams)
                coverage = len(set(query) & set(toks)) / max(1, len(set(query)))
                s *= 0.6 + 0.8 * coverage
                if wants_numbers and re.search(r"\d", passage):
                    s *= 1.15
                if passage.lstrip().startswith(("|", "```")):
                    s *= 0.85  # tables/code are dense; prefer prose unless clearly better
            if pos == 0:
                s += 0.05  # tiny lead bias for tie-breaking
            src.passages.append((pos, s, passage))


def _has_term(term: str, vocab: set, stem: bool = True, name_stem: bool = False) -> bool:
    """Whether *vocab* (a window's words) has *term* or an inflected form of it. *stem* False (names) leaves
    out the Latin-script stem rule: "Indiana" is not "Indian", "Romania" not "Romani". *name_stem* (a name in
    a question in a language that inflects names, see _NAME_INFLECTING) applies a stricter one instead."""
    if term in vocab:
        return True
    if any(c.isdigit() for c in term):  # "3.14" also matches "3.14.0"
        return any(v.startswith(term + ".") for v in vocab)
    if not stem and len(term) >= 4 and term.isalpha() and (_demonyms(term) & vocab or _demonym_places(term) & vocab):
        return True  # a name also matches its adjective or demonym ("German minimum wage" for Germany), and back
    if len(term) >= 4 and _CYRILLIC.match(term):
        # Russian and Ukrainian inflect the ending ("населения" ~ "население", "численность" ~
        # "численности", "цена" ~ "цены"): the stem is the word without its last two letters (6+ letters)
        # or its last letter (4-5 letters), followed by at most 3 letters (1 for 4-letter words), so
        # "страна" does not match "страница", "рубля" not "рубрики", "токио" not "токены".
        stem = term[:-2] if len(term) >= 6 else term[:-1]
        extra = 1 if len(term) == 4 else 3
        return any((v.startswith(stem) and len(v) - len(stem) <= extra)
                   or (v.startswith(term) and len(v) - len(term) <= 3) for v in vocab)
    if len(term) < 4:
        return False
    if term[-1] == "ه" and "؀" <= term[0] <= "ۿ":
        # Arabic ta marbuta (folded to "ه") turns into "ت" before a pronoun suffix or in the plural:
        # "رواية" (novel) ~ "روايته" (his novel), "روايات" (novels).
        stem = term[:-1]
        if any(v.startswith((stem + "ت", stem + "ات")) and len(v) - len(stem) <= 4 for v in vocab):
            return True
    if name_stem and not stem and term.isalpha() and term[0] < "Ѐ":
        # instead of the beginning rule below: "Kolumb" (Columbus) is not "Kolumbia"
        return any(_same_name(term, v) for v in vocab if v[:3] == term[:3])
    if any(v.startswith(term) and len(v) - len(term) <= 3 for v in vocab):  # "release" ~ "released", "releasing"
        return True
    if stem and len(term) >= 6 and term.isalpha() and term[0] < "Ѐ":
        # Latin-script languages also inflect and derive by changing the ending: Turkish "paneli" ~
        # "panelleri", Polish "fotowoltaika" ~ "fotowoltaiczna", Portuguese "descobriu" ~ "descobrimento".
        # A shared beginning of at least 5 letters and three quarters of the term counts, so
        # "international" does not match "internet" nor "election" "electric". A page word shorter than
        # the term is only the term without a vowel ending ("nufusu" ~ "nufus"), so "capital" is not "capita".
        need = max(5, math.ceil(0.75 * len(term)))
        head = term[:need]
        return any(v.startswith(head) and len(v) - need <= 6
                   and (len(v) >= len(term) or (len(v) == len(term) - 1 and term[-1] in "aeiouy")) for v in vocab)
    return False


# Endings that make the adjective or demonym of a place name from the name without its final vowel or "y", or from
# the whole name: English (Mexican, Italian, Korean, Argentine, Chinese, Turkish), Spanish, Italian and Portuguese
# (mexicano, española, españoles, italiani, brasileiro, japonés, francesa), French (français, chinoise, canadien),
# German (österreichisch) and Scandinavian (-isk), as they read after _fold. Not Polish "-ski": "Krakowskie
# Przedmieście" is a street in Warsaw and the "Polski Fiat" a car, so a Polish adjective stays a different word.
_DEMONYM_ENDINGS = ("an", "ian", "ean", "ine", "ese", "esi", "ish", "ano", "ana", "anos", "anas", "ani", "ane",
                    "eno", "ena", "enos", "enas", "eiro", "eira", "eiros", "eiras", "ol", "ola", "oles", "olas",
                    "ais", "aise", "aises", "ois", "oise", "oises", "es", "esa", "eses", "esas", "ien", "ienne",
                    "isch", "ische", "ischen", "ischer", "isches", "ischem", "isk", "iske", "iska")
_EN_DEMONYM_ENDINGS = ("an", "ian", "ean", "ine", "ese", "ish")
# Russian and Ukrainian adjectives of a place name: the name's stem (without its case ending: the final vowels and
# "й"), the "-и"/"-і"/"-а" of that ending with "й" when it has one, "-ск" (Ukrainian "-ськ") and an adjective ending:
# России → российский, Германии → германский, Китая → китайский, Канады → канадская, Україна → український.
_CYRILLIC_VOWELS = "аеёиоуыэюяіїєй"
_CYRILLIC_ADJECTIVE_ENDINGS = ("ий", "ый", "ой", "ая", "ое", "ие", "ые", "ого", "ому", "им", "ым", "ом", "их", "ых",
                               "ими", "ыми", "ую", "ей", "а", "е", "і", "ій", "ім", "ої", "ою", "у")


@functools.lru_cache(maxsize=4096)
def _demonyms(name: str) -> frozenset:
    """The page words (as tokenize returns them) that are the adjective or demonym of *name*: the name, or the name
    without its final vowel or "y", and a demonym ending (_DEMONYM_ENDINGS), a word longer than the name ("Mexico" →
    "mexican", "mexicano"; "España" → "española"; "Brasil" → "brasileiro"). The bare name without its final letter
    counts only for a name in "-y" ("Germany" → "German") and the "-e" form only for a name in "-ina" ("Argentina" →
    "Argentine"): "Indiana" is not "Indian", "Colombia" not "Colombo", "Romania" not "romance". In Cyrillic, the
    adjective in "-ский" ("России" → "российский"; "Колумб", Columbus, is not "колумбийский", Colombian)."""
    out: Set[str] = set()
    if _CYRILLIC.match(name):
        stem = name.rstrip(_CYRILLIC_VOWELS)
        tail = name[len(stem):]
        if len(stem) >= 3:
            heads = {stem} | ({stem + tail[0] + "й"} if tail[:1] in ("и", "і", "а") else set())
            out.update(h + s + e for h in heads for s in ("ск", "ськ") for e in _CYRILLIC_ADJECTIVE_ENDINGS)
        return frozenset(out)
    if name[0] >= "Ѐ":
        return frozenset()
    out.update(_stem(name + e) for e in _DEMONYM_ENDINGS)
    if name[-1] in "aeiuy":
        out.update(_stem(name[:-1] + e) for e in _DEMONYM_ENDINGS)
    elif name[-1] == "o":  # "Mexico" → "Mexican", but "Colombo" is not "Colombian"
        out.update(_stem(name[:-1] + e) for e in _DEMONYM_ENDINGS if e[0] != "i")
    out = {w for w in out if len(w) > len(name)}
    if name.endswith("y"):
        out.add(name[:-1])  # "Germany" → "German", "Germans"
    if name.endswith("ina"):
        out.add(name[:-1] + "e")  # "Argentina" → "Argentine", "Argentines"
    return frozenset(out)


@functools.lru_cache(maxsize=4096)
def _demonym_places(word: str) -> frozenset:
    """The other way round: the names *word* (a capitalised word in the question, "Ukrainian") is the adjective or
    demonym of, as _demonyms makes them ("ukraine"; "Indian" gives "india", not "indiana"). Only English endings
    (_EN_DEMONYM_ENDINGS): the other languages write adjectives in lower case, and "Indiana" is not the Spanish
    feminine of "India"."""
    if word[0] >= "Ѐ":
        return frozenset()
    bases = {word[:-len(e)] for e in _EN_DEMONYM_ENDINGS if word.endswith(e) and len(word) - len(e) >= 3} | {word}
    out = {b + v for b in bases for v in ("", "a", "e", "i", "o", "y")}
    if word.endswith("ine"):
        out.add(word[:-1] + "a")
    return frozenset(n for n in out if n != word and len(n) >= 4 and word in _demonyms(n))


# Polish case endings of nouns and adjectives in names (Konkurs Chopinowski, Zielona Góra), longest first, as they
# read after _fold ("ą" → "a", "ę" → "e"). "-ów" (genitive plural, folded "ow") is not one: a name ending in "-ów"
# (Kraków, Rzeszów) has no ending in the nominative.
_PL_ENDINGS = ("ami", "ach", "owi", "iem", "ego", "emu", "ych", "ich", "ymi", "imi", "om", "em", "ie", "iu", "ym",
               "im", "ej", "a", "y", "i", "e", "u", "o")


def _name_stems(word: str) -> Set[str]:
    """*word* and what is left of it without one Polish case ending (at least four letters; five without "-o", a
    vocative as often as a case ending, so "Mario" is not a form of "Maria"). The locative plural "-czech" /
    "-szech" / "-rzech" of a plural name in "-cy" / "-chy" / "-ry" gives back its stem ("w Niemczech" → "niemc",
    as "Niemcy"; "we Włoszech" → "wloch", as "Włochy"; "na Węgrzech" → "wegr", as "Węgry"). The locative "-dze"
    (6+ letters) gives back the "g" of a name in "-ga" ("w Pradze" → "prag", as "Praga"); for "-ce" see
    _pl_k_locative."""
    out = {word} | {word[:-len(e)] for e in _PL_ENDINGS
                    if word.endswith(e) and len(word) - len(e) >= (5 if e == "o" else 4)}
    for ending, stem_end in (("czech", "c"), ("szech", "ch"), ("rzech", "r")):
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            out.add(word[:-len(ending)] + stem_end)
    if len(word) >= 6 and word.endswith("dze"):
        out.add(word[:-3] + "g")
    return out


# Adjective forms whose stem is that of a name in "-ska" ("polski", "polskie", "polskim", "polskich" for "Polska"):
# the "-ce" locative of the name ("w Polsce") does not match them (the Polski Fiat, review #28). "-ska" itself is the
# name's nominative ("Polska"), so it stays.
_PL_SK_ADJECTIVE = ("ski", "skie", "skim", "skich")


def _pl_k_locative(word: str) -> Optional[str]:
    """The stem of a name in "-ka" that *word* (6+ letters) is the locative "-ce" of: "Polsce" → "polsk" (Polska),
    "Ameryce" → "ameryk" (Ameryka)."""
    return word[:-2] + "k" if len(word) >= 6 and word.endswith("ce") else None


def _same_name(term: str, word: str) -> bool:
    """Whether *word* is a case form of the name *term* in a language that inflects names (see
    _NAME_INFLECTING): both have the same stem once a case ending is taken off ("Krakowa" ~ "Krakowie",
    "Warszawy" ~ "Warszawie", "Kolumbii" ~ "Kolumbią", "Pradze" ~ "Praga"), so "Kolumbia" is not "Kolumbem"
    (Columbus), "Colombia" not "Colombo", "Romania" not "romance". A page word that is the bare stem of the term
    counts only for a name of 5+ letters in "-sk" ("Gdańska" ~ "Gdańsk"): "Indiana" is not "Indian", "Martina" not
    "Martin", "Jacka" (Jacek) not "Jack". The "-ce" locative of a name in "-ka" matches its forms except the
    adjective ones ("Polsce" ~ "Polska", not "Polski"). Only in languages that inflect names: in English "Columbia"
    is not "Columbus", in French "Guyane" not "Guyana"."""
    if word == term:
        return True
    term_stems, word_stems = _name_stems(term), _name_stems(word)
    if word in term_stems:  # the page has the bare stem
        return word.endswith("sk") and len(word) >= 5
    if term_stems & word_stems:
        return True
    for a, b, b_stems in ((term, word, word_stems), (word, term, term_stems)):
        k = _pl_k_locative(a)
        if k and k in b_stems - {b} and not b.endswith(_PL_SK_ADJECTIVE):
            return True
    return False


def topic_coverage(question: str, sources: List[SourcePassages], raw: Dict[int, List[str]]) -> Dict[int, float]:
    """Best share of the question's distinct terms found together: the title plus two adjacent passages.

    A search engine sometimes returns pages that match nothing but generic words ("date", "release"),
    and a stray sidebar link can add the topic word somewhere else on the page; their best passages
    still score > 0, so relevance needs the terms close together, not merely somewhere in the page.
    """
    terms = _key_terms(tokenize(question, query=True), question)
    groups = _term_groups(question, terms)
    names = _name_terms(question, terms)
    names |= {t for t, word in _ANY_CASE_NAMES.items() if t in terms and word.search(question)}
    name_stem = bool(names) and bool(_question_languages(question) & _NAME_INFLECTING)
    kana_names = _katakana_names(question, groups)
    anchors, scripts = _anchor_groups(question, groups)
    cyrillic = _cyrillic_names(groups) if "cyrillic" in scripts else {}
    latin_names = _latin_names(question, terms) if scripts else _NO_NAMES
    dates = _date_years(question) if scripts else set()
    out: Dict[int, float] = {}
    for s in sources:
        if not groups:
            out[s.index] = 1.0
            continue
        title_text = s.page.title or s.result.title or ""
        title = set(tokenize(title_text))
        passages = [set(tokenize(p)) for p in raw[s.index]] or [set()]
        tested: Sequence[int] = range(len(groups))
        page_groups = groups
        site_only = False  # only the question's names and numbers are tested (on the named thing's own site)
        required: List[int] = []  # and the thing's name must be there too
        if (anchors or cyrillic) and _other_script(scripts, [title] + passages):
            # A page in another script cannot have the question's own words. On the site of a thing the question
            # names in Latin letters (python.org, devguide.python.org for "Какая последняя версия Python") or in
            # Cyrillic ("какая последняя версия питона", "пайтоні"; _cyrillic_names), only those names, as the page
            # writes them ("python"), and the question's numbers are looked for (_named_site). Being on a platform
            # (github.com, wikipedia.org) is not enough for that, nor is a page without every version number of the
            # question.
            named = _named_site(groups, anchors, cyrillic, s.page.final_url or s.result.url, latin_names, title_text,
                                dates, set().union(title, *passages))
            if named:
                tested, page_groups, required = named
                site_only = True
        if names:  # names a page writes another way ("USA" as "US")
            title_aliased = _aliased_names(names, title_text)
            aliased = [_aliased_names(names, p) for p in raw[s.index]] or [set()]
        spelled: Dict[int, Set[int]] = {}  # katakana word -> the passages (-1: the title) that spell it otherwise
        in_word: Dict[int, Dict[int, float]] = {}  # katakana word -> passage -> its share in one page word
        if kana_names:
            texts = [(-1, title_text)] + list(enumerate(raw[s.index]))
            page_words = {n: {_kana_fold(m.group()) for m in _KANA_WORD.finditer(unicodedata.normalize("NFKC", text))}
                          for n, text in texts}
            for g, word in kana_names.items():
                spelled[g] = {n for n, text in texts if _kana_spelled(word, text)}
                in_word[g] = {n: max([_kana_share(word, w) for w in words] or [0.0]) for n, words in page_words.items()}
        best = 0.0
        found: Set[str] = set()
        for i in range(len(passages)):
            window = title | passages[i] | (passages[i + 1] if i + 1 < len(passages) else set())
            if names:
                found = title_aliased | aliased[i] | (aliased[i + 1] if i + 1 < len(aliased) else set())
                found |= {t for t in names if _has_term(t, window, False, name_stem)}
            shares = {g: sum(1 for t in page_groups[g] if (t in found if t in names else _has_term(t, window)))
                      / len(page_groups[g]) for g in tested}
            # A katakana word counts by how much of it one katakana word of the page holds (_kana_share), not by its
            # bigrams anywhere in the window (review #29: インデックスファンド does not spell インド).
            for g, where in spelled.items():
                if g in shares:
                    shares[g] = 1.0 if where & {-1, i, i + 1} else max(in_word[g].get(n, 0.0) for n in (-1, i, i + 1))
            score = sum(shares.values())
            # A katakana word is found when a page word holds most of it (スカイツリー, not just ツリー) or the page
            # spells it another way (_kana_spelled).
            kana_found = any(shares.get(g, 0.0) > 0.5 for g in kana_names)
            if ((names or kana_names) and not (found or kana_found) and not site_only
                    or not all(_has_term(t, window) for i in required for t in page_groups[i])):
                # not on-topic without one of the question's names (on a named site, only names are tested anyway),
                # nor on the named site without the thing's name (_named_site)
                score = min(score, len(tested) / 2)
            best = max(best, score)
            if best == len(tested):
                break
        out[s.index] = best / len(tested)
    return out


def _script(term: str) -> str:
    """The script a term is written in: "latin" for Latin letters and digits, "cjk" for Han and kana, otherwise the
    first word of the Unicode name of its first letter ("cyrillic", "arabic", "hangul", "greek")."""
    c = term[0]
    # Below Greek (U+0370), Latin Extended Additional (Vietnamese), full-width Latin letters and digits.
    if c < "Ͱ" or "Ḁ" <= c <= "ỿ" or "０" <= c <= "ｚ":
        return "latin"
    script = unicodedata.name(c, "OTHER").split()[0].lower()
    return "cjk" if script.startswith(("cjk", "hiragana", "katakana", "halfwidth", "ideographic")) else script


def _anchor_groups(question: str, groups: List[List[str]]) -> Tuple[List[int], Set[str]]:
    """In a question written in a non-Latin script, the term groups in Latin letters or digits ("Python", "3.14",
    "RFC 9110"): names and numbers a page in another language writes the same way. Returns their indices and the
    question's other scripts; nothing for a question in Latin script or without such a term. The question's script
    is decided as for the search region (search.locale.query_script: the majority of its letters, or its function
    words, so "Как настроить nginx reverse proxy" is Cyrillic): an English question with one foreign word ("Python
    Москва meetup 2026", "Can Python identifiers contain 東京?") is judged by all its words, as before (review #5)."""
    if not query_script(question):
        return [], set()
    scripts = {_script(t) for g in groups for t in g} - {"latin"}
    if not scripts:
        return [], set()
    anchors = [i for i, g in enumerate(groups) if all(_script(t) == "latin" for t in g)]
    return anchors, scripts


def _other_script(scripts: Set[str], parts: List[Set[str]]) -> bool:
    """Whether a page (its title's and passages' terms) is written in another script than the question: under a
    tenth of its distinct terms are in the question's *scripts*."""
    terms = set().union(*parts)
    if not terms:
        return False
    return sum(1 for t in terms if _script(t) in scripts) < 0.1 * len(terms)


def _site_parts(url: str) -> Tuple[List[str], int]:
    """A URL's host labels and the position of its site's name among them (see _site_label); -1 for none."""
    host = host_of(url)
    try:
        ipaddress.ip_address(host)
        return [], -1
    except ValueError:
        pass
    labels = host.split(".")
    if len(labels) < 2:
        return labels, -1
    return labels, len(labels) - (3 if len(labels) >= 3 and labels[-2] in _SECOND_LEVEL else 2)


def _site_label(url: str) -> str:
    """The name of a URL's site: the host label before the public suffix ("python" for devguide.python.org, "bbc"
    for www.bbc.co.uk), or "" for a host without one or an IP address."""
    labels, at = _site_parts(url)
    return labels[at] if at >= 0 else ""


def _subdomains(url: str) -> List[str]:
    """The host labels before the site's name ("docs" for docs.github.com; "forums", "developer" for
    forums.developer.nvidia.com)."""
    labels, at = _site_parts(url)
    return labels[:at] if at > 0 else []


def _site_words(url: str) -> Set[str]:
    """The name of a URL's site (_site_label) as question terms. A hyphenated name stays whole: python-guide.example
    is not Python's site. A name of one or two letters names a thing only on its listed domain (_SHORT_SITES):
    "mi" is also the province of Milan (comune.mi.it), "go" go.com."""
    labels, at = _site_parts(url)
    if at < 0:
        return set()
    if len(labels[at]) <= 2 and ".".join(labels[at:]) not in _SHORT_SITES:
        return set()
    return set(tokenize(labels[at]))


# Second-level labels under a country code that are not the site's name ("co" in bbc.co.uk).
_SECOND_LEVEL = frozenset("co com net org gov edu ac or ne go".split())
# The domains of things whose site's name has one or two letters (see _site_words).
_SHORT_SITES = frozenset("go.dev mi.com qt.io hp.com lg.com ea.com vk.com".split())


# Russian and Ukrainian questions often write the name of a program, product or company in Cyrillic, as it sounds:
# "питон" or "пайтон" (Python), "джава", "линукс", "віндовс", "джанго". Like a name in Latin letters (_anchor_groups),
# such a word is what a page in another script writes the same way, so on the thing's own site it is looked for as the
# site writes it. A short list, not a rule (review of the first version): matching any Cyrillic word against the site's
# name by sound also took ordinary words for names, "код" for code.org, "правда" for pravda.sk, "сигнал" for
# signal.org, "новинки" for novinky.cz. Names that are mostly an everyday word are left out: "опера", "сафари", "хром"
# (chromium), "зум" (a camera's zoom), "скала", "блендер", "сигнал", "вики", "докер" (a dock worker). Some names on it
# are an everyday word too, known collisions on the thing's own site: "питон" (the snake), "раст" and "Rust" (also
# the survival game: «как играть в раст», «системные требования Rust» take rust-lang.org's pages, review #14; no
# word of such a question tells the two apart in general), "котлин" (Kotlin Island),
# "перл" (a pearl), "андроид" (a robot), "флаттер" (aeroelastic flutter), "нода" (IT slang for a cluster's node:
# «как добавить ноду в кластер» keeps nodejs.org; not its plural "ноды", "ноди", far more often a cluster's,
# blockchain's or Blender's nodes than Node.js, so the genitive singular «версия ноды», Ukrainian «версія ноди», is a
# known miss, review #13), Ukrainian "телеграма" (a telegram);
# the everyday "телеграмма" in the forms it shares with "телеграмм" is excluded (_NOT_NAMES). Each entry: the Cyrillic
# spellings, the name as a page writes it, and the thing's other site names, as many as it has (rust-lang.org,
# nodejs.org, kotlinlang.org; mozilla.org for Firefox), or None for a name that never anchors to a site (see below).
_CYRILLIC_NAME_TABLE = (
    ("питон пайтон", "python", ()), ("джава", "java", ()), ("джаваскрипт", "javascript", ()),
    ("тайпскрипт", "typescript", ("typescriptlang",)), ("котлин", "kotlin", ("kotlinlang",)),
    ("раст", "rust", ("rust-lang",)), ("голанг", "go", ("golang",)), ("пхп", "php", ()), ("перл", "perl", ()),
    ("хаскель хаскелл", "haskell", ()), ("линукс", "linux", ("kernel",)),
    ("убунту", "ubuntu", ()), ("дебиан", "debian", ()), ("виндовс виндоус винда", "windows", None),
    ("андроид", "android", ()), ("кубернетес", "kubernetes", ()),
    ("нода", "node", ("nodejs",)), ("реакт", "react", ("reactjs",)), ("ангуляр", "angular", ()),
    ("джанго", "django", ("djangoproject",)), ("ларавел ларавель", "laravel", ()), ("флаттер", "flutter", ()),
    ("юнити", "unity", ()), ("анриал анрил", "unreal", ("unrealengine",)), ("гитхаб", "github", ()),
    ("гитлаб", "gitlab", ()), ("постгрес", "postgres", ("postgresql",)), ("монго", "mongo", ("mongodb",)),
    ("нгинкс энджинкс", "nginx", ()), ("гугл", "google", ()), ("мозилла", "mozilla", ()),
    ("фаерфокс файрфокс", "firefox", ("mozilla",)), ("майкрософт", "microsoft", ()), ("эппл", "apple", ()),
    ("айфон", "iphone", ()), ("айпад", "ipad", ()), ("макбук", "macbook", ()), ("самсунг", "samsung", ()),
    ("сяоми", "xiaomi", ("mi",)), ("хуавей", "huawei", ()), ("нвидиа нвидия энвидиа", "nvidia", ()),
    ("интел", "intel", ()), ("амд", "amd", ()), ("леново", "lenovo", ()), ("нинтендо", "nintendo", ()),
    ("плейстейшн", "playstation", ()), ("иксбокс", "xbox", ()), ("стим", "steam", ("steampowered", "steamcommunity")),
    ("дискорд", "discord", ()), ("телеграм телеграмм", "telegram", ()), ("ватсап вотсап", "whatsapp", ()),
    ("вайбер", "viber", ()), ("скайп", "skype", ()), ("тикток", "tiktok", ()), ("инстаграм", "instagram", ()),
    ("фейсбук", "facebook", ()), ("твиттер", "twitter", ()), ("ютуб ютюб", "youtube", ()), ("реддит", "reddit", ()),
    ("википедия", "wikipedia", ()), ("нетфликс", "netflix", ()), ("спотифай", "spotify", ()), ("твич", "twitch", ()),
    ("майнкрафт", "minecraft", ()), ("роблокс", "roblox", ()), ("фортнайт", "fortnite", ("epicgames",)),
    ("биткоин биткойн", "bitcoin", ()), ("эфириум", "ethereum", ()), ("чатгпт", "chatgpt", ("openai",)),
    ("опенаи", "openai", ()), ("яндекс", "yandex", ()), ("эксель", "excel", ()),
    ("фотошоп", "photoshop", ()), ("тимс", "teams", None), ("слак", "slack", ()), ("фигма", "figma", ()),
    ("ардуино", "arduino", ()), ("распберри", "raspberry", ("raspberrypi",)), ("амазон", "amazon", ()),
)
# A product's maker's site (microsoft.com for Windows, apple.com for the iPhone) does not count as the product's site
# (reviews #3, #4): its pages are about the maker's other products and full of users' content (app stores, forums,
# community answers), so a name whose only site is its maker's (айфон, эксель, фотошоп) anchors nowhere, as before.
# A maker whose site is mostly about the one product is listed (review #6): mozilla.org for Firefox
# (support.mozilla.org, mozilla.org/firefox/releases), openai.com for ChatGPT (help.openai.com; chatgpt.com, users'
# shared chats, stays a platform), epicgames.com for Fortnite. Its pages still need the name as the page writes it.
# Such a maker's site is wider than the product (review #14: developer.mozilla.org is MDN, the web's documentation;
# foundation.mozilla.org, blog.mozilla.org, platform.openai.com, store.epicgames.com are about anything the maker
# does): it counts as the product's site only on the product's part of it (_maker_part), its listed subdomains
# (_WIDE_MAKERS: support.mozilla.org, help.openai.com) and, on the main host, the paths that name the product
# (www.mozilla.org/en-US/firefox/releases/, openai.com/chatgpt/, www.epicgames.com/fortnite/). The other site names
# in the table are the thing's own (rust-lang.org, nodejs.org, kernel.org, mi.com, steampowered.com).
# None for the sites: a name whose form as a page writes it is a common word ("windows" and "teams" are "window" and "team" as
# terms, the name of many sites): it never anchors to a site, and only counts as another name of the question on a
# platform (_named_site).
# _NOT_NAMES: forms of the everyday "телеграмма" (a telegram) that the doubled-consonant spelling "телеграмм" shares
# («отправить телеграмму»); "телеграмм", "телеграммом" and the single-"м" forms stay Telegram.
_NOT_NAMES = frozenset("телеграмма телеграмму телеграмме".split())
_WIDE_MAKERS = {"mozilla": frozenset(["support"]), "openai": frozenset(["help"]), "epicgames": frozenset()}
# A Cyrillic name (_cyrillic_name): the name as a page writes it and the thing's own site names.
_CyrillicName = Tuple[str, FrozenSet[str]]
# Russian and Ukrainian spellings of one name read the same in this form: each Cyrillic letter as the Latin letter it
# sounds like ("лінукс" as "линукс", "пайтоні" as "пайтони"), a doubled consonant once ("телеграмм" as "телеграм").
_CYRILLIC_SOUNDS = str.maketrans({
    "а": "a", "б": "b", "в": "v", "г": "g", "ґ": "g", "д": "d", "е": "e", "є": "e", "ж": "Z", "з": "z", "и": "i",
    "і": "i", "ї": "i", "й": "i", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s",
    "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "ts", "ч": "h", "ш": "S", "щ": "S", "ъ": "", "ы": "i", "ь": "",
    "э": "e", "ю": "u", "я": "a"})
_CYRILLIC_WORD = re.compile("[а-яёіїєґ]{3,}")
# Noun case endings a Russian or Ukrainian writer puts on such a name ("питона", "питоне", "питоном", "пайтоні",
# "джавы", "джавою", "линуксе"), longest first. Not adjective endings: "питоновский" is not the name.
_CYRILLIC_NOUN_ENDINGS = ("ами", "ями", "ові", "еві", "ом", "ем", "єм", "ой", "ей", "ою", "ею", "єю", "ам", "ям", "ах",
                          "ях", "ов", "ев", "а", "я", "у", "ю", "е", "и", "ы", "і", "ї")
_DOUBLED_CONSONANT = re.compile(r"([^aeiou])\1+")
# Names whose stem also begins everyday words take only the endings listed: "раста", "расте", "растом" are Rust,
# "расти" (to grow) and "расту" (I grow) are not. "нода" takes the feminine endings but "-ы", "-и": "ноды", "ноди" are
# mostly the plural, nodes (review #13; the genitive singular «версия ноды» is a known miss).
_NAME_ENDINGS = {"раст": ("а", "е", "ом"), "нода": ("у", "ой", "е", "ою", "і")}
# The singular case endings of a name (a name is rarely asked about in the plural, and the plural is where it meets the
# everyday word: "андроиды" are robots, "перлы" pearls): of one ending in a consonant
# ("питона", "питону", "питоном", "питоне", Ukrainian "пайтоні", "пайтонові"; for "-й" see _J_ENDINGS), and of one in
# "-а"/"-я" in place of that ending ("джавы", "джаву", "джавой", "джаве", Ukrainian "джаві", "джавою", "вікіпедії",
# "вікіпедією"). A name in another vowel ("убунту", "монго", "юнити") does not decline.
_MASCULINE_ENDINGS = ("а", "я", "у", "ю", "ом", "ем", "єм", "е", "і", "ові", "еві")
_FEMININE_ENDINGS = ("ы", "и", "е", "у", "ю", "ой", "ей", "ою", "ею", "єю", "і", "ї")
# A name in "-й" loses it before the ending: "хуавей" → "хуавея", "хуавею", "хуавеем", Ukrainian "хуавеєм", "хуавеї".
_J_ENDINGS = ("я", "ю", "ем", "єм", "е", "і", "ї")


def _cyrillic_sound(word: str) -> str:
    return _DOUBLED_CONSONANT.sub(r"\1", word.replace("дж", "J").translate(_CYRILLIC_SOUNDS))


def _cyrillic_name_index() -> Dict[str, Tuple[_CyrillicName, bool, Tuple[str, ...]]]:
    """_CYRILLIC_NAME_TABLE by the form _cyrillic_name looks up, with whether the form is a word as it is and the
    endings it takes: each spelling (with _MASCULINE_ENDINGS when it ends in a consonant or "й"), one in "-а"/"-я"
    also without that ending, with _FEMININE_ENDINGS only ("джавы", "джаву" for "джава"; "нод" alone is not "нода"),
    one in "-й" also without it, with _J_ENDINGS only ("хуавея", "хуавеем" for "хуавей"); one in another vowel ("убунту", "монго") only as it is, so "сон" (sleep) is not a form of a name. A name with listed
    endings (_NAME_ENDINGS) takes only those."""
    out: Dict[str, Tuple[_CyrillicName, bool, Tuple[str, ...]]] = {}
    for spellings, latin, sites in _CYRILLIC_NAME_TABLE:
        term = tokenize(latin)[0]
        site_names = frozenset() if sites is None else frozenset({term} | {t for s in sites for t in tokenize(s)})
        entry = (term, site_names)
        for spelling in spellings.split():
            vowel = spelling[-1] in "аеёиоуыэюяіїє"
            endings = () if vowel else _NAME_ENDINGS.get(spelling, _MASCULINE_ENDINGS)
            out[_cyrillic_sound(spelling)] = (entry, True, endings)
            if spelling.endswith(("а", "я")):
                out[_cyrillic_sound(spelling[:-1])] = (entry, False, _NAME_ENDINGS.get(spelling, _FEMININE_ENDINGS))
            elif spelling.endswith("й"):
                out[_cyrillic_sound(spelling[:-1])] = (entry, False, _J_ENDINGS)
    return out


_CYRILLIC_NAMES = _cyrillic_name_index()
# The same names in Latin letters, as question terms, with the thing's other site names from _CYRILLIC_NAME_TABLE
# ("firefox" → mozilla, "rust" → rust-lang, "chatgpt" → openai, "steam" → steampowered): a Cyrillic name counts like
# the Latin name, so the Latin name gets the same sites (review #12).
_LATIN_SITE_NAMES = {tokenize(latin)[0]: frozenset(t for s in sites for t in tokenize(s))
                     for _, latin, sites in _CYRILLIC_NAME_TABLE if sites}
# Each Cyrillic name as a page writes it, by its question term ("window" → "windows"; _title_writes).
_CYRILLIC_LATIN = {tokenize(latin)[0]: frozenset([latin]) for _, latin, _ in _CYRILLIC_NAME_TABLE}
_NO_NAMES: Mapping[str, FrozenSet[str]] = {}
# A year a question gives as a date, not a version: before a word for "year" ("в 2026 году", "у 2026 році", "2026 г.",
# "с 2024-го года", "2026年", "2026년") or after "в"/"во"/"у"/"in" ("в 2026", "в 2024-м"). "Unity 2022", "Office 2021"
# stay numbers to look for, and so does a year right after a name in Latin letters ("CES 2026 года", "FIFA 2026 года",
# "Toyota Camry 2024 года": an edition or a model year; not before 年/년, _CJK_YEAR), or after a name in Cyrillic
# (_cyrillic_name, in any case form: "телевизор самсунг 2024 года", "огляд хуавей 2025 року", "ноутбуки леново 2023
# года", review #14), and one next to a word for a version or a release ("в 2021 версии", "версии 2022 года", "2022
# года выпуска", review #13). A year the question also writes elsewhere not as a date ("Unity 2023 LTS вышла в 2023
# году?") stays a number to look for: it is one question term.
_YEAR = r"(?:19|20)\d\d"
_DATE_YEAR = re.compile(rf"(?<![\w.])({_YEAR})(?=(?:-[а-яіє]{{1,3}})?\s*(?:год|рок|рік|році|г\.|г(?!\w)|р\.|年|년))"
                        rf"|(?<!\w)(?:в|во|у|in)\s+({_YEAR})(?![\w.])", re.IGNORECASE)
_VERSION_WORD = r"(?:верси|версі|выпуск|випуск)"
_VERSION_AFTER = re.compile(rf"(?:-[а-яіє]{{1,3}})?\s*(?:(?:год|рок|рік|році)\w*\s+)?{_VERSION_WORD}", re.IGNORECASE)
_VERSION_BEFORE = re.compile(rf"\w*{_VERSION_WORD}\w*|[A-Za-z][\w.+#-]*", re.IGNORECASE)
# "Python 2026年の最新バージョン" is "Python's latest version in 2026": in Japanese, Chinese and Korean the year before
# 年/년 stays a date after a name too.
_CJK_YEAR = re.compile(r"\s*[年년]")
_YEAR_SUFFIX = re.compile(r"-[а-яіє]{1,3}(?!\w)", re.IGNORECASE)
# Every year of a question as a term of its own ("2023", "2024-го"; not in "2023.2" or "12026").
_ANY_YEAR = re.compile(rf"(?<![\w.]){_YEAR}(?!\w|\.\d)")
# The longest word before a year that is looked at as a name or a word for a version: a longer run of letters is
# neither, and walking back over it for every year would take quadratic time ("2024г,2024г,…", review #14).
_MAX_WORD = 64
_WORD_QUOTES = "([«\"'„“"


def _date_years(question: str) -> Set[str]:
    """The years *question* gives as a date (_DATE_YEAR), as question terms: on a named site they are not looked for
    (_named_site). Not one next to a word for a version (_VERSION_AFTER, _VERSION_BEFORE), nor, before a word for
    "year", one right after a name in Latin letters or in Cyrillic (_cyrillic_name), nor a year the question also
    writes elsewhere not as a date."""
    out: Set[str] = set()
    at: Set[int] = set()  # where the dates are
    for m in _DATE_YEAR.finditer(question):
        n = 1 if m.group(1) else 2
        if _VERSION_AFTER.match(question, m.end(n)):
            continue
        if n == 1 and not _CJK_YEAR.match(question, m.end(n)):  # the word right before the year ("в 2026" has "в")
            end = m.start(n)
            while end and question[end - 1].isspace():
                end -= 1
            start = end
            while start and end - start <= _MAX_WORD and not question[start - 1].isspace():
                start -= 1
            word = question[start:end].strip(_WORD_QUOTES)
            if end - start <= _MAX_WORD and (_VERSION_BEFORE.fullmatch(word) or _cyrillic_name(word.lower())):
                continue
        at.add(m.start(n))
        out.add(m.group(n))
        suffix = _YEAR_SUFFIX.match(question, m.end(n))  # "2024-м", "2024-го" are one question term
        if suffix:
            out.add((m.group(n) + suffix.group()).lower())
    for m in _ANY_YEAR.finditer(question):
        if m.start() not in at:  # also a version or an edition: the term is looked for
            out = {y for y in out if not y.startswith(m.group())}
    return out


@functools.lru_cache(maxsize=1024)
def _cyrillic_name(term: str) -> Optional[_CyrillicName]:
    """The name a Cyrillic question term writes (_CYRILLIC_NAME_TABLE), as a page writes it, with the site names of
    the thing: "питона" → ("python", {"python"}), "пайтоні" too, "нодой" → ("node", {"node", "nodej"}). The term as it
    is or without a noun case ending (_CYRILLIC_NOUN_ENDINGS, a stem of 3+ letters); None for another term."""
    if not _CYRILLIC_WORD.fullmatch(term) or term in _NOT_NAMES:
        return None
    forms = [(term, "")] + [(term[:-len(e)], e) for e in _CYRILLIC_NOUN_ENDINGS
                            if term.endswith(e) and len(term) - len(e) >= 3]
    for form, ending in forms:
        found = _CYRILLIC_NAMES.get(_cyrillic_sound(form))
        if found and (ending in found[2] if ending else found[1]):
            return found[0]
    return None


def _cyrillic_names(groups: List[List[str]]) -> Dict[int, _CyrillicName]:
    """The question's one-word term groups that are a name written in Cyrillic (_cyrillic_name), by index."""
    out: Dict[int, _CyrillicName] = {}
    for i, g in enumerate(groups):
        entry = _cyrillic_name(g[0]) if len(g) == 1 else None
        if entry:
            out[i] = entry
    return out


# Sites whose pages are about anything their users or other projects put there (an encyclopedia, a video or code
# host, a blog or social platform, a store, a portal) and hosts of other projects' sites (someone.github.io,
# x.netlify.app, x.readthedocs.io): being on one does not make a page about the question. "Как удалить репозиторий
# на гитхабе?" is not answered by github.com/someone/recipes, nor "Что пишет Wikipedia о Чернобыле?" by the article
# on Monty Python.
_PLATFORM_SITES = frozenset("""wikipedia wikimedia wiktionary wikia fandom youtube youtu google blogspot blogger github
    gitlab bitbucket sourceforge medium substack wordpress tumblr livejournal reddit quora stackoverflow stackexchange
    twitter facebook instagram tiktok linkedin pinterest amazon ebay aliexpress yandex vk vkontakte dzen habr
    pikabu rutube vimeo dailymotion twitch netlify vercel herokuapp readthedocs pages firebaseapp appspot glitch
    replit notion wix squarespace weebly gitbook hashnode archive imgur flickr soundcloud spotify steampowered
    steamcommunity apple microsoft roblox chatgpt figma discord""".split())


def _named_site(groups: List[List[str]], anchors: List[int], cyrillic: Dict[int, _CyrillicName],
                url: str, latin_names: Mapping[str, FrozenSet[str]] = _NO_NAMES, title: str = "",
                dates: Set[str] = frozenset(),
                words: Set[str] = frozenset()) -> Optional[Tuple[List[int], List[List[str]], List[int]]]:
    """For a page in another script than the question, on the site of a thing the question names, in Latin letters
    (python.org for "Какая последняя версия Python") or in Cyrillic (_cyrillic_names: "версия питона"): the term groups
    to test, the question's names and numbers (anchors) and its Cyrillic names, and the term groups with each Cyrillic
    name as the page writes it ("python"). None on another site, and on a platform (_PLATFORM_SITES), except its own
    pages (_platform_page), when the question names no other thing that the page's title has: "Как удалить репозиторий
    на GitHub?" needs its other words there, and the platform's name alone never counts. A
    second name is tested too, in either script: "питон в Docker" and "Python на виндовс" need it on python.org.
    On a platform, and on a forum or mailing list of the site (_forum_page), the other name is a Cyrillic one or one of
    *latin_names* (_latin_names: "iPhone", not "HD"), in the page's *title* as a name is written (_title_writes), and
    neither a platform nor a product of this platform (_platform_name); the platform's (or forum's site's) own name is
    then not tested. On the thing's own site, its name is not tested either when the question has another name or a
    number to test: it is then only required (the third list), a page without it is not about the thing. A generic
    word in Latin letters ("на PC", "в MP3", "4K"; _generic_latin) and a year among *dates* (_date_years: "в 2026 году")
    are not looked for anywhere: no question about the thing is answered by its pages for having them.

    One rule over all of that (review #13): the site can only make a page more relevant when the page's *words* (its
    title and text) have every version-like number of the question, that is every number in Latin letters or digits
    other than a generic one and a year among *dates* ("S25", "RTX 5090", "5.5", "24.04", "Unity 2022", "CES 2026
    года"). Without one, None: the page is judged as on any other site. The site's or platform's own name never stands
    in for a number, nor counts as one of the tested groups when the question has another (review #14)."""
    site = _site_words(url)
    if not site:
        return None
    # The name itself is the site's name ("python"; "rust-lang" for раст, "nodejs" for нода), in Latin letters too
    # ("Rust" on blog.rust-lang.org, "Firefox" on support.mozilla.org; _LATIN_SITE_NAMES, review #12); on a maker's
    # site wider than the thing only on the thing's part of it (_maker_part, review #14).
    named = {i for i in anchors if any(t in site or _LATIN_SITE_NAMES.get(t, frozenset()) & site and _maker_part(url, t)
                                       for t in groups[i])}
    named |= {i for i, (term, names) in cyrillic.items() if names & site and (term in site or _maker_part(url, term))}
    if not named:
        return None
    # Review #13: «Обзор Samsung Galaxy S25 на ютубе» took "Samsung Galaxy S24 review - YouTube" for 2 of 3, «Что нового
    # в Ubuntu 24.04 LTS?» "Ubuntu 22.04 LTS released" on ubuntu.com: a page without one of the question's numbers is
    # about another version, whatever names it shares.
    if any(any(c.isdigit() for t in groups[i] for c in t) and not all(map(_generic_latin, groups[i]))
           and not set(groups[i]) <= dates and not all(_has_term(t, words) for t in groups[i])
           for i in set(anchors) - named):
        return None
    # A year the question gives as a date ("в 2026 году"; _date_years) is not looked for: the site's pages about the
    # thing are not dated by it. A year that names a version ("Unity 2022") is, as any other number.
    tested = sorted(i for i in set(anchors) | set(cyrillic)
                    if i in named or not (all(map(_generic_latin, groups[i])) or set(groups[i]) <= dates))
    page_groups = [[cyrillic[i][0]] if i in cyrillic else g for i, g in enumerate(groups)]
    label = _site_label(url)
    if (label in _PLATFORM_SITES and not _platform_page(url)) or _forum_page(url):
        # The platform's own name ("GitHub", "гитхаб") is not enough, nor a number with it ("видео с ютуба в 2026
        # году" is not answered by any video of 2026), nor a generic word in Latin letters ("в HD", "в mp3"); another
        # name of the question is, and is looked for too. The same on the users' pages of the thing's own site
        # (discuss.python.org for "последняя версия питона"). What such a page is about is its title: its body and
        # description carry the same lines on every page ("Join my Discord", "Our Telegram channel", "Watch on
        # Android", a forum signature), so the other name counts only in the title (review #7). Nor does the name of
        # a platform or messenger, nor a product of this platform ("YouTube Shorts", "Discord Nitro"): a video, a
        # stream, a server or a repository has those in its title for being there ("Funny cat #shorts", "Nitro
        # giveaway server", "copilot-prompts"), not for being about them (_platform_name), even when the title is
        # about both (known limit: HEAD dropped those too). That is for a platform's pages only: on a forum of another site
        # (discuss.python.org: "Telegram bot with asyncio - Python Help") a messenger is the subject. The title must
        # write the name as a name is written (_title_writes, review #14): "Windows", "Teams", "Friends", not the
        # everyday words "How to clean windows", "Top 10 NBA teams", "Me and my friends prank".
        platform = label in _PLATFORM_SITES
        others = {i for i in set(tested) - named if (i in cyrillic or all(t in latin_names for t in groups[i]))
                  and not (platform and any(_platform_name(t, label) for t in page_groups[i]))
                  and all(_title_writes(_CYRILLIC_LATIN[cyrillic[i][0]] if i in cyrillic else latin_names[t], title)
                          for t in groups[i])}
        if not others:
            return None
        # The platform's own name (and the thing's name on its own forum: "Python Help") is on every page there, in
        # its title and its site's name: tested, it would be a free point, so that "Обзор iPhone 17 на ютубе" took
        # "iPhone 16 review - YouTube" for 2 of 3 (review #12). Only the other names and the numbers are tested.
        tested = [i for i in tested if i not in named]
    # On the thing's own site its name is on nearly every page too (review #14: «Как запустить Python скрипт в Docker
    # на Windows» took python.org's "Python Releases for Windows" for 2 of 3, Docker unchecked). With another name or
    # a number to test, the name is only required: a page without it is no more relevant than without the others.
    required = [i for i in tested if i in named]
    if len(required) < len(tested):
        tested = [i for i in tested if i not in required]
    else:
        required = []
    return tested, page_groups, required


def _maker_part(url: str, term: str) -> bool:
    """Whether *url* is on the part of its site that is the thing *term*'s (a question term, "firefox"): any page of a
    site that is not a maker's wider than the thing (_WIDE_MAKERS); on one, its listed subdomains (support.mozilla.org)
    and, on the main host, a path that names the thing (www.mozilla.org/en-US/firefox/releases/)."""
    label = _site_label(url)
    if label not in _WIDE_MAKERS:
        return True
    subdomains = [s for s in _subdomains(url) if s != "www"]
    if subdomains:
        return len(subdomains) == 1 and subdomains[0] in _WIDE_MAKERS[label]
    return term in tokenize(_URL_PATH_SPLIT.sub(" ", _url_path(url)))


_URL_PATH_SPLIT = re.compile(r"[\W_]+")
# A word in Latin letters and digits, with its apostrophes, hyphens and dots ("iPhone's", "Windows-11", "Node.js",
# "python.org"); not the other letters a question writes it next to ("YouTubeでiPhone").
_LATIN_RUN = re.compile(r"[A-Za-z\u00c0-\u024f0-9]+(?:['’‐‑.-][A-Za-z\u00c0-\u024f0-9]+)*")
_POSSESSIVE = re.compile(r"['’]s?$")
_RUN_PARTS = re.compile("[‐‑.-]")
# Marks that join a name written in lowercase to a repository, package, file or account name ("python/cpython",
# "my_python_bot", "@python"): there it is the name.
_IDENTIFIER_MARKS = frozenset("/_@")


def _spellings(run: str) -> List[str]:
    """A word in Latin letters (_LATIN_RUN) without a possessive, and its hyphen- or dot-joined parts: "Windows-11" →
    "Windows-11", "Windows", "11"."""
    run = _POSSESSIVE.sub("", run)
    return [run] + _RUN_PARTS.split(run)


def _title_writes(forms: FrozenSet[str], title: str) -> bool:
    """Whether a page's *title* writes a name as a name: a word, or a hyphen- or dot-joined part of one ("Windows-11",
    "Python.org"), that is one of its *forms* (lowercase: as the question writes it, or as a page writes a Cyrillic
    name, "windows"), with a capital letter or as part of an identifier ("python/cpython", "python.org"). Not the
    everyday word ("clean windows", "NBA teams"), nor another form of it ("Tkinter window" for "Windows"; review #14).
    Known limit: a title that starts with the everyday word ("Unity in diversity speech") or is written in capitals."""
    for m in _LATIN_RUN.finditer(title):
        run = m.group()
        identifier = ("." in run or title[m.start() - 1:m.start()] in _IDENTIFIER_MARKS
                      or title[m.end():m.end() + 1] in _IDENTIFIER_MARKS)
        if any(w.lower() in forms and (identifier or w != w.lower()) for w in _spellings(run)):
            return True
    return False

# Users' pages on a thing's own site, where they ask, discuss and report (review #6): forums and mailing lists by their
# subdomain (discuss.python.org, mail.python.org, lore.kernel.org, forums.developer.nvidia.com, users.rust-lang.org)
# or path (community.intel.com/t5/…, support.discord.com/hc/…/community/posts/…, support.mozilla.org/…/questions/…);
# also a Discourse forum by its usual subdomain (discourse.ubuntu.com, discourse.haskell.org, discourse.mozilla.org),
# a Q&A site (ask.fedoraproject.org, ask.libreoffice.org), talk.* and bbs.archlinux.org (review #14).
_FORUM_SUBDOMAINS = frozenset("""discuss discourse forum forums community communities discussion discussions users
    internals lore mail lists bugs answers groups ask talk bbs""".split())
_FORUM_PATH = re.compile(r"/(?:community/posts|forums?|t5|questions)/", re.IGNORECASE)
# A project's announcement list on its list server is its own release news, not users' posts (review #7):
# lists.debian.org/debian-announce/…, mail.python.org/archives/list/python-announce-list@python.org/…; a forum topic
# whose title has the word ("discuss.python.org/t/how-to-announce-a-package") stays a forum page.
_LIST_SUBDOMAINS = frozenset("lists mail".split())
_ANNOUNCE_LIST = re.compile(r"/[\w.]+-announce(?:-list)?(?:[@/]|$)", re.IGNORECASE)


def _forum_page(url: str) -> bool:
    """Whether *url* is a forum or mailing list page of its site (_FORUM_SUBDOMAINS, _FORUM_PATH), not an announcement
    list (_ANNOUNCE_LIST): it counts like a platform's page in _named_site."""
    path = _url_path(url)
    subdomains = _subdomains(url)
    if _LIST_SUBDOMAINS.intersection(subdomains) and _ANNOUNCE_LIST.search(path):
        return False
    return bool(_FORUM_SUBDOMAINS.intersection(subdomains)) or bool(_FORUM_PATH.search(path))


# The platform's own pages about itself, by the subdomain right before its name (docs.github.com,
# help.steampowered.com) or the path (_PLATFORM_OWN_PATHS): a question about the platform is answered there. Not for
# a company with many products (google, microsoft, apple, amazon, yandex): support.google.com/mail is about Gmail, not
# "гугл аккаунт". Not under a host of users' sites (docs.github.io is a user's site, see _USER_HOSTS), nor on a
# platform whose users name their own subdomains (_USER_SUBDOMAINS: a user's site may be called "blog" or "learn").
_FIRST_PARTY_SUBDOMAINS = frozenset("docs help support developer developers learn blog about status".split())
_OWN_SUBDOMAINS = {"github": frozenset("desktop cli resources education skills".split()),
                   "roblox": frozenset(["create"])}
_MULTI_PRODUCT = frozenset("google microsoft apple amazon yandex".split())
# Platforms that host users' sites under their own domain (someone.medium.com, someone.wordpress.com,
# someone.substack.com, someone.weebly.com) next to their own subdomains: a subdomain there is not taken for theirs.
_USER_SUBDOMAINS = frozenset("medium wordpress substack weebly".split())
# Hosts whose every subdomain is a user's site (also livejournal.com, tumblr.com).
_USER_HOSTS = ("github.io", "gitlab.io", "bitbucket.io", "sourceforge.io", "netlify.app", "vercel.app",
               "readthedocs.io", "pages.dev", "herokuapp.com", "firebaseapp.com", "web.app", "appspot.com", "glitch.me",
               "replit.app", "blogspot.com", "hashnode.dev", "fandom.com", "wikia.org", "gitbook.io", "notion.site",
               "wixsite.com", "livejournal.com", "tumblr.com")
# Paths of a platform's own pages: Wikipedia's help pages (Help:, Справка:, Довідка:; not its articles, nor its
# project pages, Wikipedia: / WP: / Википедия: in any language, which are mostly where users ask, discuss, report and
# write: help desks, noticeboards, the Signpost, WikiProjects, de Wikipedia:Auskunft, ja Wikipedia:井戸端; such a page
# counts like an article, by another name of the question, review #5), YouTube's pages about YouTube (a list of them:
# any other path is a video, a channel, a hashtag, a feed, a post or a redirect), GitHub's pages about the product (not
# a user's or a repository). A product's platform whose top-level paths are not its users' names (Discord, Figma,
# Spotify, Roblox, ChatGPT; review #7: discord.com/download, figma.com/release-notes, spotify.com/us/premium,
# roblox.com/download): its download, release notes, changelog, pricing and plan pages, after a locale ("/us",
# "/de-en"), are its own. Not on platforms whose top-level paths are users' names (twitch.tv/downloads is a streamer).
_PRODUCT_PAGES = re.compile(r"(?:/[a-z]{2}(?:-[a-z]{2,4})?)?/(?:downloads?|release-notes|changelog|whats-new|pricing"
                            r"|premium|nitro|blog)(?:[/?#]|$)", re.IGNORECASE)
_PLATFORM_OWN_PATHS = {
    "wikipedia": re.compile(r"/wiki/(?:help|справка|довідка):", re.IGNORECASE),
    "youtube": re.compile(r"/(?:premium|about|howyoutubeworks|creators|t|yt|intl|kids|ads|jobs|new)(?:[/?#]|$)",
                          re.IGNORECASE),
    "github": re.compile(r"/(?:features|pricing|about|security|enterprise)(?:[/?#]|$)", re.IGNORECASE),
    "discord": _PRODUCT_PAGES, "figma": _PRODUCT_PAGES, "spotify": _PRODUCT_PAGES, "roblox": _PRODUCT_PAGES,
    "chatgpt": _PRODUCT_PAGES,
}
# Names that on a platform's page say where the page is or where its author is, not what it is about (review #7,
# _named_site): the platforms (_PLATFORM_SITES; not the makers of many products, _MULTI_PRODUCT: "Google Drive" or
# "Apple TV" in a video's title is its subject) and messengers and creators' channels, and each platform's own
# products, which its users' pages carry in their titles for being there ("#shorts", "LIVE", "Nitro giveaway",
# "copilot-prompts", a "Free Robux" game). The platform's pages about them are its own pages (_platform_page).
_PLATFORM_NAMES = frozenset(t for w in (_PLATFORM_SITES - _MULTI_PRODUCT) | set(
    """telegram whatsapp viber skype signal patreon boosty snapchat threads kick wechat steam""".split()) for t in tokenize(w))
_PLATFORM_PRODUCTS = {label: frozenset(t for w in words.split() for t in tokenize(w)) for label, words in (
    ("youtube", "shorts music premium studio kids live"), ("youtu", "shorts music premium studio kids live"),
    ("instagram", "reels stories live"), ("tiktok", "live"), ("twitch", "prime turbo"),
    ("github", "copilot actions codespaces pages gist"), ("discord", "nitro"), ("spotify", "premium"),
    ("roblox", "robux premium"), ("reddit", "premium"))}


def _platform_name(term: str, label: str) -> bool:
    """Whether a question's term, as a page writes it, names a platform or messenger (_PLATFORM_NAMES) or a product of
    the platform *label* (_PLATFORM_PRODUCTS): on that platform's users' pages it is no other name of the question."""
    return term in _PLATFORM_NAMES or term in _PLATFORM_PRODUCTS.get(label, frozenset())


def _url_path(url: str) -> str:
    """The decoded path of *url* ("/wiki/Википедия:Значимость"), "" when it does not parse."""
    try:
        return unquote(urlsplit(url).path or "")
    except ValueError:
        return ""


def _platform_page(url: str) -> bool:
    """Whether *url*, on a platform (_PLATFORM_SITES), is one of the platform's own pages about itself (see
    _FIRST_PARTY_SUBDOMAINS): docs.github.com/…/deleting-a-repository, en.wikipedia.org/wiki/Help:Contents,
    youtube.com/premium; not github.com/someone/recipes, someone.github.io, a YouTube video, a Wikipedia article or
    project page (Wikipedia:Help_desk)."""
    label = _site_label(url)
    host = host_of(url)
    if label in _MULTI_PRODUCT or any(host.endswith("." + h) for h in _USER_HOSTS):
        return False
    before = _subdomains(url)
    if (before and label not in _USER_SUBDOMAINS
            and before[-1] in _FIRST_PARTY_SUBDOMAINS | _OWN_SUBDOMAINS.get(label, frozenset())):
        return True
    pattern = _PLATFORM_OWN_PATHS.get(label)
    if pattern is None:
        return False
    return bool(pattern.match(_url_path(url)))


# Names a page often writes differently from the question: "USA" as "US" or "United States" ("us" alone is a
# stopword, so the abbreviation is looked for as written); "Mac" as "macOS" or "Mac OS X" (python.org/downloads/macos,
# review #12).
_NAME_ALIASES = {"mac": re.compile(r"\bmac ?OS(?: ?X)?\b", re.IGNORECASE),
                 "usa": re.compile(r"\bU\.?S\.?(?:A\.?)?(?![\w.])|\bUnited States\b"),
                 "uk": re.compile(r"\bU\.?K\.?(?![\w.])|\bUnited Kingdom\b|\b(?:Great )?Britain\b")}
# Aliased names that count as names however the question writes them, as a whole word: "на mac" as "на Mac"
# (review #13), not "macbook" or "imac". «мак» is not on the Cyrillic list: it is the everyday word for a poppy.
_ANY_CASE_NAMES = {"mac": re.compile(r"(?<![\w.-])mac(?![\w-])", re.IGNORECASE)}


def _aliased_names(names: Set[str], text: str) -> Set[str]:
    """The question's *names* that *text* writes as one of their aliases (see _NAME_ALIASES)."""
    return {n for n in names if n in _NAME_ALIASES and _NAME_ALIASES[n].search(text)}


# Latin-script words that are no one's name: formats, qualities, devices in general ("скачать видео с ютуба в HD",
# "в MP3", "в Full HD"), and a number with a unit of resolution or frame rate ("1080p", "4K", "60fps"; also with the
# Cyrillic letter a Russian keyboard types for it, "4К", "1080р", review #7).
_GENERIC_LATIN = frozenset("""hd sd hq fhd uhd hdr full ultra pc pdf app apps apk api faq tv usb vpn ok ai dvd cd sms
    id ui ux os vs pro free online video audio download mp3 mp4 m4a aac wav flac ogg mkv avi mov wmv flv webm mpeg mpg
    hevc gif png jpg jpeg webp heic svg bmp fps url doc docx xls xlsx ppt pptx txt csv zip rar""".split())
_GENERIC_NUMBER = re.compile(r"\d+(?:p|k|fps?|hz|к|р)")
_LATIN_WORD = re.compile(r"[A-Za-z\u00c0-\u024f][\w'’‐‑-]*")


def _latin_names(question: str, terms: List[str]) -> Dict[str, FrozenSet[str]]:
    """Coverage terms of the words in Latin letters of a question in another script that are written with a capital
    letter ("Python", "GitHub", "iPhone", "Docker", also first in the question: in a Cyrillic question a Latin word
    is not capitalised for starting it), except generic ones (_GENERIC_LATIN: "HD", "PDF", "Online"): names. Each
    with the words that write it, in lowercase ("friend" → "friends"; _title_writes)."""
    keep = set(terms)
    out: Dict[str, FrozenSet[str]] = {}
    for m in _LATIN_WORD.finditer(question):
        word = m.group()
        if any(c.isupper() for c in word) and not _generic_latin(word.lower()):
            names = [t for t in tokenize(word) if t in keep]
            for run in _LATIN_RUN.findall(word):
                for t in tokenize(run):
                    if t in names:
                        out[t] = out.get(t, frozenset()).union(_spellings(run.lower()))
            for t in names:
                out.setdefault(t, frozenset([t]))
    return out


def _generic_latin(term: str) -> bool:
    """Whether a word or term in Latin letters is a generic one (_GENERIC_LATIN, _GENERIC_NUMBER), not a name."""
    return term in _GENERIC_LATIN or bool(_GENERIC_NUMBER.fullmatch(term))


_CAPITALISED = re.compile(r"(?P<start>^|[.!?¿¡:;]\s*)?(?P<word>[^\W\d_][\w'’‐‑-]*)")


def _name_terms(question: str, terms: List[str], acronyms_only: bool = False) -> Set[str]:
    """Coverage terms of the question's capitalised words not at the start of a sentence: names and
    acronyms ("Токио", "DSGVO", "La Liga"). The most specific words of a question, so a page with none
    of them ("Население Японии…" for "численность населения Токио") is not on-topic, however many
    generic words it shares. *acronyms_only*: only words written in capitals ("USA", not German "Jahr")."""
    keep = set(terms)
    out: Set[str] = set()
    for m in _CAPITALISED.finditer(question):
        word = m.group("word")
        if acronyms_only and not (len(word) > 1 and word.isupper()):
            continue
        if m.group("start") is None and word[0].isupper():
            out.update(t for t in tokenize(word) if t in keep)
    return out


_KANA_HANGUL_RUN = re.compile(f"[{_KATAKANA}]+|[{_HIRAGANA}]+|[{_HANGUL}]+")


def _term_groups(question: str, terms: List[str]) -> List[List[str]]:
    """The coverage terms grouped by word: the bigrams of one kana or Hangul word ("ラーメン" → ラー, ーメ,
    メン) count as one term together, so a page matching a long loanword is not taken for one that
    matches most of the question. Han runs stay split: they often hold several words."""
    run_of: Dict[str, int] = {}
    if any(c >= "぀" for c in question):
        for n, m in enumerate(_KANA_HANGUL_RUN.finditer(_prepare(question))):
            for t in tokenize(m.group()):
                run_of.setdefault(t, n)
    groups: List[List[str]] = []
    by_run: Dict[int, List[str]] = {}
    for t in terms:
        n = run_of.get(t)
        if n is None:
            groups.append([t])
        elif n in by_run:
            by_run[n].append(t)
        else:
            by_run[n] = [t]
            groups.append(by_run[n])
    return groups


# Latin-script languages whose names take case endings ("populacja Krakowa", "w Krakowie").
_NAME_INFLECTING = frozenset({"pl"})
_KATAKANA_RUN = re.compile(f"[{_KATAKANA}]{{3,}}")


def _katakana_names(question: str, groups: List[List[str]]) -> Dict[int, str]:
    """The *groups* that are a katakana word of 3+ characters, by index, with the word in its matching form
    (_kana_fold). Japanese writes foreign names and loanwords in katakana (スカイツリー, ディズニーランド,
    ニンテンドースイッチ): like a capitalised name in a Latin-script question, such a word is what tells the
    question apart from its neighbours, so a page with none of them (東京タワー for 東京スカイツリーの高さ) is not
    on-topic however many other terms it shares. How the page may spell the word instead: _kana_spelled."""
    if not any("゠" <= c <= "ヿ" or "ｦ" <= c <= "ﾟ" for c in question):
        return {}
    runs = [(set(tokenize(m.group())), m.group()) for m in _KATAKANA_RUN.finditer(_prepare(question))]
    out: Dict[int, str] = {}
    for i, g in enumerate(groups):
        if len(g) >= 2:
            for bigrams, word in runs:
                if set(g) <= bigrams:
                    out[i] = _kana_fold(word)
                    break
    return out


# Spelling variants of one katakana word read the same after _kana_fold: "ヴァイオリン" / "バイオリン", "ウイルス" /
# "ウィルス", "コンピューター" / "コンピュータ", "ﾗｰﾒﾝ" / "ラ－メン" / "ラーメン". Only whole katakana words compare
# (review #27): matching inside other text found オランダ in 読んだ and イタリア in 書いた本.
_KANA_LETTER = "ァ-ヺヽヾー"  # after NFKC: full-width katakana and the long-vowel mark
_KANA_DASHES = "\\-‐-―−"  # dashes a page may type for ー or between the parts of a name
_KANA_WORD = re.compile(f"[{_KANA_LETTER}](?:[{_KANA_LETTER}]|[・゠{_KANA_DASHES}](?=[{_KANA_LETTER}]))*")
_KANA_SMALL = str.maketrans({**dict(zip("ァィゥェォヮヵヶヂヅ", "アイウエオワカケジズ")), "・": None, "゠": None})
_VU = re.compile("ヴ([アイエオ]?)")
_VU_ROW = {"": "ブ", "ア": "バ", "イ": "ビ", "エ": "ベ", "オ": "ボ"}
# Everyday words written in katakana in the question and otherwise on a page: ("PC" for パソコン, "TV" for テレビ).
_KANA_ALIASES = {"パソコン": re.compile(r"(?<![A-Za-z])PC(?![A-Za-z])"), "テレビ": re.compile(r"(?<![A-Za-z])TV(?![A-Za-z])")}
# Words a question writes in katakana (loanwords long at home in Japanese, plants and animals by the biological
# convention) and a page often in hiragana or kanji. A short list, not a rule: the reading of a katakana word
# in hiragana is often an ordinary word (イクラ / いくら "how much", ドイツ / どいつ "who").
_KANA_FORMS = {
    "タバコ": ("たばこ", "煙草"), "ジャガイモ": ("じゃがいも", "じゃが芋", "馬鈴薯"), "タマネギ": ("たまねぎ", "玉ねぎ", "玉葱"),
    "ニンジン": ("にんじん", "人参"), "ショウガ": ("しょうが", "生姜"), "ダイコン": ("だいこん", "大根"),
    "カボチャ": ("かぼちゃ", "南瓜"), "サツマイモ": ("さつまいも", "さつま芋", "薩摩芋"), "ホウレンソウ": ("ほうれん草",),
    "キュウリ": ("きゅうり", "胡瓜"), "トウモロコシ": ("とうもろこし",), "シイタケ": ("しいたけ", "椎茸"),
    "ワサビ": ("わさび", "山葵"), "リンゴ": ("りんご", "林檎"), "ミカン": ("みかん", "蜜柑"), "ブドウ": ("ぶどう", "葡萄"),
    "イチゴ": ("いちご", "苺"), "スイカ": ("すいか", "西瓜"), "サクラ": ("さくら", "桜"), "ヒマワリ": ("ひまわり", "向日葵"),
    "ウナギ": ("うなぎ", "鰻"), "マグロ": ("まぐろ", "鮪"), "サンマ": ("さんま", "秋刀魚"), "イワシ": ("いわし", "鰯"),
    "ウサギ": ("うさぎ",), "キツネ": ("きつね", "狐"), "タヌキ": ("たぬき", "狸"), "ネズミ": ("ねずみ", "鼠"),
    "テンプラ": ("てんぷら", "天ぷら", "天麩羅"),
}
# Words written in katakana for emphasis (adjectives, "recommended", "irritated") and otherwise in hiragana or
# kanji with any ending ("きれいな", "綺麗に", "おすすめの"): found anywhere, these readings are not other words.
_KANA_EMPHASIS = {"キレイ": ("きれい", "綺麗"), "オススメ": ("おすすめ", "お勧め", "お薦め"), "イライラ": ("いらいら",),
                  "カワイイ": ("かわいい", "可愛い"), "ステキ": ("すてき", "素敵")}
# A hiragana form may be followed by a particle: "たばこの煙", but not "しょうがない".
_KANA_FORM_PARTICLES = "から|より|まで|など|って|[のはがをにでともやへ]"


def _kana_fold(text: str) -> str:
    """The matching form of the katakana words in *text* (other text is only NFKC-normalised): half-width katakana
    made full-width, small vowels as full-size ones (ィ → イ), ヴ as the B row (ヴァ → バ), a dash between katakana
    as ー, the middle dot dropped, and a final ー dropped from a word of 3+ other kana (コンピューター → コンピュータ;
    スキー, カレー keep it). A ー inside a word stays: ビール is not ビル."""
    return _KANA_WORD.sub(_kana_fold_word, unicodedata.normalize("NFKC", text))


def _kana_fold_word(m: "re.Match[str]") -> str:
    word = re.sub(f"[{_KANA_DASHES}]", "ー", m.group()).translate(_KANA_SMALL)
    if "ヴ" in word:
        word = _VU.sub(lambda v: _VU_ROW[v.group(1)], word)
    if word.endswith("ー") and len(word.replace("ー", "")) >= 3:
        word = word.rstrip("ー")
    return word


def _kana_spelled(word: str, text: str) -> bool:
    """Whether a page passage *text* spells the question's katakana *word* (in its _kana_fold form) some other
    way, always as a whole word: another katakana spelling of the whole katakana word (ウィルス, バイオリン), or of
    its end when the word has 4+ letters, since Japanese compounds loanwords without a space (コロナウィルス,
    ニンテンドー・スイッチ; インド is not the end of マインド), an abbreviation of the word or the word abbreviated
    (_kana_abbreviates), a common Latin alias (PC, ＴＶ), or a hiragana or kanji form from _KANA_FORMS (たばこ, 玉ねぎ,
    じゃが芋) or _KANA_EMPHASIS (きれい)."""
    text = unicodedata.normalize("NFKC", text)
    alias = _KANA_ALIASES.get(word)
    if (alias and alias.search(text)) or any(form in text for form in _KANA_EMPHASIS.get(word, ())):
        return True
    for m in _KANA_WORD.finditer(text):
        whole = _kana_fold(m.group())
        if whole == word or (len(word) >= 4 and whole.endswith(word)) or _kana_abbreviates(word, whole):
            return True
    return any(_kana_form(form).search(text) for form in _KANA_FORMS.get(word, ()))


def _kana_share(word: str, page_word: str) -> float:
    """How much of the question's katakana *word* one katakana word of a page holds (both in their _kana_fold form):
    all of it when the page word contains it (スカイツリータウン, インドカレー), the share of its bigrams when the page
    word is a part of it (サーバ for サーバー: 2 of 3; ニンテンドー for ニンテンドースイッチ: 4 of 9), nothing
    otherwise: a word that only begins the same (ディズニーシー for ディズニーランド, インドア for インドネシア) or holds
    its letters scattered (インデックスファンド for インド) is another word."""
    if word in page_word:
        return 1.0
    if len(page_word) >= 2 and page_word in word:
        return (len(page_word) - 1) / (len(word) - 1)
    return 0.0


# Common katakana abbreviations and the words they shorten. A short list, not a rule (review #29): a generic
# "same beginning, the rest in order" test took スマイルホーム for スマホ, スペシャルインタビュー for スペイン and
# イラストレーション for イラン.
_KANA_ABBREVIATIONS = {
    "スマホ": ("スマートフォン",), "パソコン": ("パーソナルコンピューター", "パーソナルコンピュータ"),
    "リモコン": ("リモートコントローラー", "リモートコントロール"), "エアコン": ("エアコンディショナー",),
    "コンビニ": ("コンビニエンスストア",), "デジカメ": ("デジタルカメラ",), "アプリ": ("アプリケーション",),
    "ファミレス": ("ファミリーレストラン",), "テレビ": ("テレビジョン",), "アニメ": ("アニメーション",),
    "スーパー": ("スーパーマーケット",), "コスパ": ("コストパフォーマンス",), "パトカー": ("パトロールカー",),
    "セクハラ": ("セクシャルハラスメント", "セクシュアルハラスメント"), "パワハラ": ("パワーハラスメント",),
    "ワープロ": ("ワードプロセッサー", "ワードプロセッサ"), "アメフト": ("アメリカンフットボール",),
    "エンタメ": ("エンターテインメント", "エンターテイメント"), "インフラ": ("インフラストラクチャー",),
    "マスコミ": ("マスコミュニケーション",), "ゲーセン": ("ゲームセンター",), "メアド": ("メールアドレス",),
}
_KANA_ABBREVIATION_PAIRS = {(_kana_fold(short), _kana_fold(long))  # in their _kana_fold form
                            for short, longs in _KANA_ABBREVIATIONS.items() for long in longs}


def _kana_abbreviates(a: str, b: str) -> bool:
    """Whether one of two katakana words (in their _kana_fold form) is a listed abbreviation of the other
    (_KANA_ABBREVIATIONS: スマホ ~ スマートフォン, パソコン ~ パーソナルコンピュータ, either way)."""
    return (a, b) in _KANA_ABBREVIATION_PAIRS or (b, a) in _KANA_ABBREVIATION_PAIRS


@functools.lru_cache(maxsize=128)
def _kana_form(form: str) -> "re.Pattern[str]":
    """A pattern for a hiragana or kanji *form* of a word as a whole word: no hiragana (kanji) right before a
    form that starts with hiragana (kanji), none right after one that ends with it, except a particle after
    hiragana ("人参を", not "100人参加"; "しょうがを", not "しょうがない")."""
    def script(c: str) -> str:
        return _HIRAGANA if re.match(f"[{_HIRAGANA}]", c) else _HAN
    before = f"(?<![{script(form[0])}])"
    end = script(form[-1])
    after = f"(?![{end}])" if end == _HAN else f"(?:(?![{end}])|(?={_KANA_FORM_PARTICLES}))"
    return re.compile(before + re.escape(form) + after)


def on_topic(coverage: float) -> bool:
    """More than half of the question's terms must appear in the source."""
    return coverage > 0.5


def select(src: SourcePassages, budget: int) -> List[str]:
    chosen: List[Tuple[int, str]] = []
    used = 0
    ranked = sorted(src.passages, key=lambda p: p[1], reverse=True)
    for pos, score, text in ranked:
        if score <= 0.05 and chosen:
            break
        limit = min(900, budget) if not chosen else 900  # the first passage must fit the budget too
        if len(text) > limit:
            text = text[:limit].rsplit(" ", 1)[0] + " …"
        if used + len(text) > budget and chosen:
            continue
        chosen.append((pos, text))
        used += len(text)
        if used >= budget:
            break
    chosen.sort()
    return [t for _, t in chosen]


def _readable(r: SearchResult) -> bool:
    if GOOGLE_NEWS_ARTICLE.match(r.url):
        return False
    host = host_of(r.url)
    return not any(host == h or host.endswith("." + h) for h in _UNREADABLE_HOSTS)


_HUB_PATH = re.compile(r"(?:^|/)(?:index\.[a-z]{3,5})?$", re.IGNORECASE)


# "What is the latest version of X", in the languages the tool is asked in: the project's releases, download or
# changelog page answers it with the number and its date, so such a page of a host is read before its other pages.
_LATEST_VERSION = re.compile(
    r"\b(?:latest|newest|most\s+recent)\s+(?!.{0,200}?\b(?:album|movie|film|song|single|episode|season|book|music|track)s?\b)"
    r"(?:(?!(?:album|movie|film|song|single|episode|season|book|music|track|game)s?\b)"
    r"[\w.+#-]+\s+){0,3}?(?:version|release)\b(?!\s+(?:from|by|on|of\s+the|dates?)\b)"
    r"|\bcurrent\s+(?:stable\s+|lts\s+)(?:version|release)\b"
    r"|\bcurrent\s+version\s+of\s+(?-i:[A-Z])[\w.+#-]*\s*\??\s*$"
    r"|(?:последн|новейш|актуальн|свеж|текущ)\w*\s+(?:\S+\s+){0,2}?(?:верси|релиз)"
    r"|(?:останн|найнов|актуальн|поточн)\w*\s+(?:\S+\s+){0,2}?(?:версі|реліз)"
    r"|\b(?:neueste|aktuelle)\w*\s+(?:\S+\s+){0,2}?(?:version|release)"
    r"|\bderni[eè]re\s+version\s+(?:stable\s+)?(?:de|du|d['’])|\bversion\s+la\s+plus\s+r[eé]cente"
    r"|\b[uú]ltim[ao]\s+(?:versi[oó]n|vers[aã]o)|\bversi[oó]n\s+m[aá]s\s+reciente|\bvers[aã]o\s+mais\s+recente"
    r"|\bultima\s+versione|\bversione\s+pi[uù]\s+recente"
    r"|\bnajnowsz\w*\s+wersj|\ben\s+(?:son|güncel)\s+sürüm|最新(?:版本|バージョン|版|的版本)|최신\s*버전",
    re.IGNORECASE)
_RELEASE_PATH = re.compile(r"/(?:releases?|downloads?|changelog|change-log|release-notes|releasenotes|whatsnew)"
                           r"(?=[/._-]|$)", re.IGNORECASE)
# Press releases and news items about changes are not a project's release page.
_PRESS_PATH = re.compile(r"/(?:press|news|newsroom|media|pressroom)(?=[/._-]|$)", re.IGNORECASE)


def _specificity(r: SearchResult, terms: Set[str], latest_version: bool = False) -> float:
    """How well a result's title names the question's terms; index/hub pages lose ties, and for a question
    about the latest version a releases/download/changelog page wins them."""
    score = float(len(terms & set(tokenize(r.title or ""))))
    path = urlsplit(r.url).path or "/"
    if _HUB_PATH.search(path):
        score -= 0.5
    if latest_version and _RELEASE_PATH.search(path) and not _PRESS_PATH.search(path):
        score += 0.75
    return score


def pick_candidates(results: List[SearchResult], limit: int, question: str = "") -> List[SearchResult]:
    """Prefer readable URLs and domain diversity, keeping rank order between hosts.

    Each host's first slot goes to its result whose title best matches the question (rank breaks
    ties), not simply to its first result: "What's new in Python 3.15" beats the docs' "What's new"
    index that happened to rank higher; for "latest version of X" the host's releases or download page
    wins a tie. A host's other results follow after every host had one.
    """
    terms = set(tokenize(question, query=True))
    latest = bool(_LATEST_VERSION.search(question))
    seen_urls: Set[str] = set()
    by_host: Dict[str, List[SearchResult]] = {}
    for r in results:
        key = canonical(r.url)
        if key in seen_urls or not _readable(r):
            continue
        seen_urls.add(key)
        by_host.setdefault(host_of(r.url), []).append(r)
    first: List[SearchResult] = []
    second: List[Tuple[int, SearchResult]] = []
    order = {id(r): i for i, r in enumerate(results)}
    for group in by_host.values():
        best = max(group, key=lambda r: (_specificity(r, terms, latest), -order[id(r)])) if terms else group[0]
        first.append(best)
        second.extend((order[id(r)], r) for r in group if r is not best)
    second.sort(key=lambda pair: pair[0])
    return (first + [r for _, r in second])[:limit]


def interleave(outcomes: List[SearchOutcome]) -> List[SearchResult]:
    out: List[SearchResult] = []
    lists = [o.results for o in outcomes]
    for i in range(max((len(x) for x in lists), default=0)):
        for lst in lists:
            if i < len(lst):
                out.append(lst[i])
    return out


# Questions about the present: they also go to the news backends (kind="auto").
NEWSY = re.compile(
    r"\b(?:news|latest|breaking|this\s+(?:week|month)|today|tonight|yesterday|last\s+(?:night|week)|just\s+(?:announced|released|happened)|"
    r"right\s+now|recent(?:ly)?|headlines?)\b|новост\w*|сегодня|вчера|на\s+этой\s+неделе|последни\w+",
    re.IGNORECASE)


@dataclass
class ResearchResult:
    question: str
    freshness: str
    outcomes: List[SearchOutcome]
    sources: List[SourcePassages]
    failures: List[Tuple[SearchResult, str]]
    unread: List[SearchResult]
    elapsed: float
    off_topic: List[SearchResult] = field(default_factory=list)
    include_domains: Tuple[str, ...] = ()
    exclude_domains: Tuple[str, ...] = ()
    dropped_domain: int = 0  # search results outside the domain scope (not read)


def run_research(
    rt: Runtime,
    question: str,
    freshness: str = "any",
    max_sources: int = 5,
    kind: str = "auto",
    max_chars: int = 9000,
    include_domains: Sequence[str] = (),
    exclude_domains: Sequence[str] = (),
) -> ResearchResult:
    started = time.monotonic()
    question = " ".join(question.split())[:500]
    if not question:
        raise ValueError("question must not be empty")
    max_sources = max(1, min(int(max_sources), 8))
    scope = DomainScope.of(include_domains, exclude_domains)
    kinds = [kind] if kind in ("web", "news", "tech") else ["web"]
    if kind == "auto" and (freshness in ("day", "week", "month") or NEWSY.search(question)):
        kinds.append("news")  # a question about this week, today or the latest news is a news question too
    scoped = {"include_domains": scope.include, "exclude_domains": scope.exclude} if scope.active else {}

    def search_kinds(which: List[str]) -> List[SearchOutcome]:
        with ThreadPoolExecutor(max_workers=len(which)) as pool:
            futures = [pool.submit(rt.search.search, question, k, freshness, max(10, max_sources * 2), **scoped)
                       for k in which]
            return [f.result() for f in futures]

    outcomes = search_kinds(kinds)
    if kind == "auto" and "news" not in kinds and not any(o.results for o in outcomes):
        outcomes += search_kinds(["news"])  # web search failed or found nothing: news may still have something
    # Candidates are filtered again before anything is read, whatever the search layer did.
    results, dropped_domain = scope.filter(interleave(outcomes))
    dropped_domain += sum(getattr(o, "dropped_domain", 0) for o in outcomes)
    candidates = pick_candidates(results, max_sources + 3, question)

    pages: Dict[int, Page] = {}
    raws: Dict[int, List[str]] = {}
    failures: List[Tuple[SearchResult, str]] = []
    off_topic: List[SearchResult] = []
    deadline = started + READ_DEADLINE
    pool = ThreadPoolExecutor(max_workers=min(5, max(1, len(candidates))), thread_name_prefix="fw-read")
    try:
        futures = {}
        queue = list(enumerate(candidates))
        # Start max_sources reads; start a spare whenever one fails or turns out to be off-topic.
        def outside_scope(url: str) -> Optional[str]:
            # Asked before every hop: a redirect out of the scope is refused before that host (or its
            # robots.txt) is contacted at all.
            return None if scope.allows(url) else f"redirected outside the domain scope (to {host_of(url) or '?'})"

        scoped_read = {"url_check": outside_scope} if scope.active else {}

        def launch() -> None:
            idx, cand = queue.pop(0)
            futures[pool.submit(rt.reader.read, cand.url, "none", True, rt.config.timeout, **scoped_read)] = (idx, cand)

        for _ in range(min(max_sources, len(queue))):
            launch()
        while futures and len(pages) < max_sources:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            done, _ = wait(list(futures), timeout=remaining, return_when=FIRST_COMPLETED)
            if not done:
                break
            for fut in done:
                idx, cand = futures.pop(fut)
                try:
                    page = fut.result()
                    if scope.active and not scope.allows(page.final_url or cand.url):
                        # A page served from the cache was not checked hop by hop: its final URL still counts.
                        host = host_of(page.final_url) or "?"
                        raise FetchError("scope", f"redirected outside the domain scope (to {host})")
                    if len(page.text.strip()) < 200:
                        raise FetchError("empty", "no readable text (JavaScript-only page, paywall or binary)")
                    passages = split_passages(page.text[:80000])
                    coverage = topic_coverage(question, [SourcePassages(0, cand, page)], {0: passages})[0]
                    if not on_topic(coverage):
                        off_topic.append(cand)
                        if queue:
                            launch()
                        continue
                    pages[idx] = page
                    # Passages are ranked and quoted without navigation and repeated blocks (drop_boilerplate).
                    raws[idx] = split_passages(drop_boilerplate(page.text[:80000], page.nav_blocks)) or passages
                except FetchError as exc:
                    failures.append((cand, str(exc)))
                    if queue:
                        launch()
                except Exception as exc:  # defensive: one broken page must not sink the brief
                    failures.append((cand, f"internal error: {type(exc).__name__}"))
                    if queue:
                        launch()
        out_of_time = time.monotonic() >= deadline
        for fut, (idx, cand) in futures.items():
            if not fut.done() and out_of_time:
                failures.append((cand, "timed out"))
            fut.cancel()  # not needed any more (enough relevant sources); listed as unread instead
    finally:
        pool.shutdown(wait=False)

    ordered = sorted(pages)[:max_sources]  # search rank order; citations are 1..n without gaps
    sources = [SourcePassages(i + 1, candidates[idx], pages[idx]) for i, idx in enumerate(ordered)]
    raw = {i + 1: raws[idx] for i, idx in enumerate(ordered)}
    score_passages(question, sources, raw)
    budget = max(400, max_chars // max(1, len(sources))) if sources else 0
    for s in sources:
        s.passages = [(0, 0.0, t) for t in select(s, budget)]
    read_urls = ({canonical(s.result.url) for s in sources} | {canonical(c.url) for c, _ in failures}
                 | {canonical(r.url) for r in off_topic})
    unread = [r for r in results if canonical(r.url) not in read_urls and _readable(r)][:4]
    return ResearchResult(question, freshness, outcomes, sources, failures, unread, time.monotonic() - started,
                          off_topic, scope.include, scope.exclude, dropped_domain)
