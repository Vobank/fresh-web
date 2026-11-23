"""web_research: search, read the best sources in parallel, extract relevant passages with citations.

No LLM calls: passages are verbatim excerpts ranked with BM25 plus small bonuses.
"""

from __future__ import annotations

import functools
import math
import unicodedata
import re
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple
from urllib.parse import urlsplit

from .domains import DomainScope
from .fetcher import FetchError
from .reader import GOOGLE_NEWS_ARTICLE, Page
from .runtime import Runtime
from .search import SearchOutcome, SearchResult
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
    text = unicodedata.normalize("NFC", text).replace("İ", "i")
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
    for src in sources:
        for pos, passage in enumerate(raw[src.index]):
            toks = tokens[(src.index, pos)]
            s = bm25.score(q_terms, toks)
            if s > 0:
                bigrams = set(zip(toks, toks[1:]))
                s += 0.6 * len(q_bigrams & bigrams)
                coverage = len(set(q_terms) & set(toks)) / max(1, len(set(q_terms)))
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
    name_stem = bool(names) and bool(_question_languages(question) & _NAME_INFLECTING)
    kana_names = _katakana_names(question, groups)
    out: Dict[int, float] = {}
    for s in sources:
        if not groups:
            out[s.index] = 1.0
            continue
        title_text = s.page.title or s.result.title or ""
        title = set(tokenize(title_text))
        passages = [set(tokenize(p)) for p in raw[s.index]] or [set()]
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
            shares = [sum(1 for t in g if (t in found if t in names else _has_term(t, window))) / len(g)
                      for g in groups]
            # A katakana word counts by how much of it one katakana word of the page holds (_kana_share), not by its
            # bigrams anywhere in the window (review #29: インデックスファンド does not spell インド).
            for g, where in spelled.items():
                shares[g] = 1.0 if where & {-1, i, i + 1} else max(in_word[g].get(n, 0.0) for n in (-1, i, i + 1))
            score = sum(shares)
            # A katakana word is found when a page word holds most of it (スカイツリー, not just ツリー) or the page
            # spells it another way (_kana_spelled).
            kana_found = any(shares[g] > 0.5 for g in kana_names)
            if (names or kana_names) and not (found or kana_found):
                score = min(score, len(groups) / 2)  # not on-topic without one of the question's names
            best = max(best, score)
            if best == len(groups):
                break
        out[s.index] = best / len(groups)
    return out


# Names a page often writes differently from the question: "USA" as "US" or "United States" ("us" alone is a
# stopword, so the abbreviation is looked for as written).
_NAME_ALIASES = {"usa": re.compile(r"\bU\.?S\.?(?:A\.?)?(?![\w.])|\bUnited States\b"),
                 "uk": re.compile(r"\bU\.?K\.?(?![\w.])|\bUnited Kingdom\b|\b(?:Great )?Britain\b")}


def _aliased_names(names: Set[str], text: str) -> Set[str]:
    """The question's *names* that *text* writes as one of their aliases (see _NAME_ALIASES)."""
    return {n for n in names if n in _NAME_ALIASES and _NAME_ALIASES[n].search(text)}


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


def _specificity(r: SearchResult, terms: Set[str]) -> float:
    """How well a result's title names the question's terms; index/hub pages lose ties."""
    score = float(len(terms & set(tokenize(r.title or ""))))
    if _HUB_PATH.search(urlsplit(r.url).path or "/"):
        score -= 0.5
    return score


def pick_candidates(results: List[SearchResult], limit: int, question: str = "") -> List[SearchResult]:
    """Prefer readable URLs and domain diversity, keeping rank order between hosts.

    Each host's first slot goes to its result whose title best matches the question (rank breaks
    ties), not simply to its first result: "What's new in Python 3.15" beats the docs' "What's new"
    index that happened to rank higher. A host's other results follow after every host had one.
    """
    terms = set(tokenize(question, query=True))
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
        best = max(group, key=lambda r: (_specificity(r, terms), -order[id(r)])) if terms else group[0]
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
    if kind == "auto" and freshness in ("day", "week", "month"):
        kinds.append("news")
    with ThreadPoolExecutor(max_workers=len(kinds)) as pool:
        scoped = {"include_domains": scope.include, "exclude_domains": scope.exclude} if scope.active else {}
        futures = [pool.submit(rt.search.search, question, k, freshness, max(10, max_sources * 2), **scoped)
                   for k in kinds]
        outcomes = [f.result() for f in futures]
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
                    raws[idx] = passages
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
