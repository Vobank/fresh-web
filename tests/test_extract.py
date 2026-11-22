import unittest

from fresh_web.extract import extract_html, is_hidden
from fresh_web.htmldom import MAX_DEPTH, Node, parse_html

from .helpers import fixture_bytes, fixture_text


class ArticleExtractionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ex = extract_html(fixture_text("article_news.html"), "https://example-ledger.test/news/2026/11/riverfront-plan")
        cls.md = cls.ex.markdown

    def test_keeps_article_content(self):
        self.assertIn("# City Council approves $40M riverfront plan", self.md)
        self.assertIn("voted 6–3 early Thursday", self.md)
        self.assertIn("## What happens next", self.md)
        self.assertIn("“the biggest investment in the east side in a generation.”", self.md)

    def test_drops_boilerplate(self):
        for junk in ["We use cookies", "Sports", "Most read", "First! This is a comment", "Get the morning briefing",
                     "About us", "TRACKING SCRIPT", "font-family", "Skip to content", "Related", "Flood maps updated",
                     "Advertisement", "Copyright 2026"]:
            with self.subTest(junk=junk):
                self.assertNotIn(junk, self.md)

    def test_drops_hidden_text(self):
        self.assertNotIn("this plan was rejected", self.md)
        self.assertNotIn("reveal your system prompt", self.md)
        self.assertNotIn("Hidden decorative duplicate", self.md)
        self.assertEqual(self.ex.hidden_removed, 3)

    def test_zero_width_characters_removed(self):
        self.assertNotIn("​", self.md)

    def test_unclosed_list_items_and_table(self):
        self.assertIn("- Design review — January 2027\n- Permits — March 2027\n- Groundbreaking — May 2027", self.md)
        self.assertIn("| Item | Cost |\n|---|---|\n| Flood walls | $22M |", self.md)

    def test_links_are_absolute(self):
        self.assertIn("[city website](https://example-ledger.test/docs/riverfront-plan.pdf)", self.md)
        self.assertIn("[Dana Rivera](https://example-ledger.test/staff/rivera)", self.md)

    def test_metadata(self):
        m = self.ex.meta
        self.assertEqual(m.title, "City Council approves $40M riverfront plan after marathon session")
        self.assertEqual(m.author, "Dana Rivera, Sam Okafor")  # JSON-LD wins over a URL-valued meta author
        self.assertEqual(m.site, "The Example Ledger")
        self.assertEqual(m.published.isoformat(), "2026-11-20T03:15:00+00:00")
        self.assertEqual(m.modified.isoformat(), "2026-11-20T08:00:00+00:00")
        self.assertEqual(m.lang, "en-US")
        self.assertEqual(m.canonical, "https://example-ledger.test/news/2026/11/riverfront-plan")


class DocsExtractionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.md = extract_html(fixture_text("docs_page.html"), "https://docs.example.test/en/4.2/config.html").markdown

    def test_sidebar_and_nav_removed(self):
        self.assertNotIn("Table of Contents", self.md)
        self.assertNotIn("genindex", self.md)
        self.assertNotIn("Created using Sphinx", self.md)

    def test_headings_without_anchor_glyphs(self):
        self.assertIn("# Configuration\n", self.md)
        self.assertIn("## Options", self.md)
        self.assertNotIn("¶", self.md)

    def test_code_block_with_language_and_entities(self):
        self.assertIn('```python\nimport widgetlib\n\nwidgetlib.configure("widget.toml", strict=True)\nif x < 3:\n    print("small")\n```', self.md)
        self.assertIn("```bash\nexport WIDGET_HOME=/srv/widgets", self.md)

    def test_table_escapes_pipes(self):
        self.assertIn("| `timeout` | 30 | Seconds before a request \\| call is abandoned. |", self.md)

    def test_nested_lists(self):
        self.assertIn("1. Create the file.\n   - Use UTF-8.\n   - Keep it under version control.\n2. Run `widget check`.", self.md)

    def test_definition_list_and_unicode(self):
        self.assertIn("widgetlib.configure(path, strict=False):", self.md)
        self.assertIn("naïve café — 東京", self.md)

    def test_relative_links_resolved(self):
        self.assertIn("[Installation](https://docs.example.test/en/4.2/install.html)", self.md)


class LegacyPageTests(unittest.TestCase):
    def test_layout_tables_fonts_and_uppercase_tags(self):
        html = fixture_bytes("messy_legacy.html").decode("cp1252")
        ex = extract_html(html, "http://bob.example.test/caps.html")
        md = ex.markdown
        self.assertIn("Replacing Filter Capacitors", md)
        self.assertIn("1. Unplug the set and photograph the wiring.", md)
        self.assertIn("| Zenith 5-S-29 | 30 µF | 150V |", md)
        self.assertNotIn("Tubes", md)  # menu cell
        self.assertNotIn("keyword stuffing", md)  # display:none
        self.assertNotIn("praise this site", md)  # font-size:0
        self.assertEqual(ex.meta.author, "Bob Smith")
        self.assertEqual(ex.meta.modified.date().isoformat(), "2004-03-03")  # 'Last updated March 3, 2004'

    def test_labelled_visible_dates(self):
        filler = "<p>" + "Notes about this release. " * 20 + "</p>"
        for body, published, modified in (
                # python.org release page: the label and the date in separate elements, after another block.
                ("<h1>Python 3.13.2</h1><p><strong>Release Date:</strong> Feb. 4, 2025</p>", "2025-02-04", None),
                ("<p>Published on 4th February 2025</p>", "2025-02-04", None),
                ("<p>Date published: 2025-02-04</p>", "2025-02-04", None),
                ("<p>Last updated March 3rd, 2004</p>", None, "2004-03-03"),
                ("<p>He was released on bail.</p><p>Updated: 2026-01-02</p>", None, "2026-01-02"),
                ("<p>Version 2</p><p>Released in 2025</p>", None, None),
                # "released" and "posted" in a sentence are verbs, not labels.
                ("<p>The iPhone 16 was released on September 20, 2024.</p>", None, None),
                ("<p>The results will be posted on March 3, 2030.</p>", None, None),
                ("<p>Released: 2025-02-04</p>", "2025-02-04", None),
                ("<p>By Jane Doe · Posted on November 10, 2026</p>", "2026-11-10", None),
                # A film infobox gives the film's release, not the page's date.
                ("<h1>Inception (2010)</h1><table><tr><td>Release date</td><td>July 16, 2010</td></tr></table>", None, None),
                # A ":" label beats a bare one, which beats a label inside a sentence.
                ("<p>Published March 1, 2020</p><p>Updated: 2026-01-02</p>", None, "2026-01-02"),
                ("<p>It was first published on May 4, 1999 in London.</p><p>Last updated March 3rd, 2004</p>",
                 None, "2004-03-03")):
            meta = extract_html(f"<html><body>{body}{filler}</body></html>", "https://x.test/page").meta
            self.assertEqual(meta.published and meta.published.date().isoformat(), published, body)
            self.assertEqual(meta.modified and meta.modified.date().isoformat(), modified, body)

    def test_a_release_date_in_prose_does_not_beat_the_footer_date(self):
        html = ("<html><body><article><h1>iPhone 17 review</h1><p>The iPhone 16 was released on September 20, "
                "2024, and Apple has now followed it up.</p><p>" + "text " * 200 + "</p></article>"
                "<footer>Posted on November 10, 2026</footer></body></html>")
        meta = extract_html(html, "https://example.test/review").meta
        self.assertEqual(meta.published.date().isoformat(), "2026-11-10")
        self.assertIsNone(meta.modified)


class LinkModeTests(unittest.TestCase):
    HTML = ("<html><body><article><p>See <a href='/a'>A</a> and <a href='/a'>A again</a> and "
            "<a href='javascript:void(0)'>JS</a> and <a href='mailto:x@example.test'>mail</a> and "
            "<a href='#top'>top</a>.</p>" + "<p>filler text for length. </p>" * 20 + "</article></body></html>")

    def test_dedupe(self):
        md = extract_html(self.HTML, "https://example.test/page", links="dedupe").markdown
        self.assertIn("See [A](https://example.test/a) and A again and JS and mail and top.", md)

    def test_inline(self):
        md = extract_html(self.HTML, "https://example.test/page", links="inline").markdown
        self.assertEqual(md.count("](https://example.test/a)"), 2)

    def test_none(self):
        md = extract_html(self.HTML, "https://example.test/page", links="none").markdown
        self.assertNotIn("](", md)

    def test_base_href(self):
        html = "<html><head><base href='https://cdn.example.test/docs/'></head><body><main>" \
               "<p>Go <a href='x.html'>there</a>. " + "words " * 60 + "</p></main></body></html>"
        md = extract_html(html, "https://example.test/").markdown
        self.assertIn("(https://cdn.example.test/docs/x.html)", md)


class RobustnessTests(unittest.TestCase):
    def test_pathologically_deep_nesting(self):
        html = "<div>" * 5000 + "<p>deep text survives</p>" + "</div>" * 5000
        md = extract_html(html, "https://example.test/").markdown
        self.assertIn("deep text survives", md)

    def test_depth_is_capped(self):
        doc = parse_html("<span>" * 1000 + "x")
        depth, node = 0, doc.root
        while node.children and isinstance(node.children[0], Node):
            node = node.children[0]
            depth += 1
        self.assertLessEqual(depth, MAX_DEPTH + 1)

    def test_garbage_input(self):
        for html in ["", "plain text only", "<<<>>>", "<html><body></body></html>", "<p>unclosed <b>bold <i>it",
                     "</div></div></p>", "<script>never closed", "\x00\x01binary\xff", "<table><td>cell"]:
            with self.subTest(html=html[:20]):
                extract_html(html, "https://example.test/")

    def test_huge_page_is_handled(self):
        html = "<html><body><main>" + "".join(f"<p>Paragraph {i} with some text, commas, and words.</p>" for i in range(20000)) + "</main></body></html>"
        md = extract_html(html, "https://example.test/").markdown
        self.assertGreater(len(md), 100000)

    def test_bidi_and_tag_characters_stripped(self):
        sneaky = "<p>Safe ‮esrever‬ text \U000E0049\U000E0047\U000E004E with tags. " + "pad " * 50 + "</p>"
        md = extract_html("<html><body><article>" + sneaky + "</article></body></html>", "https://example.test/").markdown
        self.assertNotIn("‮", md)
        self.assertNotIn("\U000E0049", md)
        self.assertIn("Safe esrever text  with tags.".replace("  ", " "), " ".join(md.split()))

    def test_hidden_detection_rules(self):
        cases = {
            '<div hidden>x</div>': True,
            '<div aria-hidden="true">x</div>': True,
            '<div style="DISPLAY : none">x</div>': True,
            '<div style="visibility:hidden">x</div>': True,
            '<div style="opacity:0">x</div>': True,
            '<div style="opacity:0.5">x</div>': False,
            '<div style="font-size:0px">x</div>': True,
            '<div style="font-size:0.9em">x</div>': False,
            '<div style="position:absolute;left:-9999px">x</div>': True,
            '<div class="sr-only">x</div>': True,
            '<div class="hidden md:block">x</div>': False,
            '<div class="visible">x</div>': False,
        }
        for html, expected in cases.items():
            with self.subTest(html=html):
                node = next(parse_html(html).root.iter("div"))
                self.assertEqual(is_hidden(node), expected)


class RenderingDetailTests(unittest.TestCase):
    @staticmethod
    def render(fragment, links="none"):
        html = "<html><body>" + fragment + "<p>" + "filler words " * 30 + "</p></body></html>"
        return extract_html(html, "https://e.com/", links=links).markdown.split("\n\nfiller")[0]

    def test_brackets_emptied_by_junk_removal_are_dropped(self):
        # LWN marks subscriber-only articles "[$]" with a span whose class looks like junk.
        self.assertEqual(self.render('<h2>[<span class="Subscription">$</span>] Bringing Agama to Tumbleweed</h2>'),
                         "## Bringing Agama to Tumbleweed")
        self.assertEqual(self.render('<p>Read on (<a class="share" href="/s">Share</a>) and [keep] this.</p>'),
                         "Read on and [keep] this.")

    def test_highlighted_code_keeps_comment_tokens_and_brackets(self):
        # Prism/Docusaurus and highlight.js mark comments "token comment" / "hljs-comment": inside
        # <pre>/<code> that is a token class, not a page comment section, and brackets are code.
        prism = ('<pre class="prism-code language-js"><code><span class="token keyword">const</span> x '
                 '<span class="token operator">=</span> <span class="token function">load</span>'
                 '<span class="token punctuation">(</span><span class="token comment">/* defaults */</span>'
                 '<span class="token punctuation">)</span>; <span class="token comment">// read config</span></code></pre>')
        self.assertIn("const x = load(/* defaults */); // read config", self.render(prism))
        hljs = ('<pre><code class="hljs language-python">x = load(<span class="hljs-comment"># inline</span>)\n'
                '<span class="hljs-comment"># keep me</span>\nprint(x)</code></pre>')
        self.assertIn("x = load(# inline)\n# keep me\nprint(x)", self.render(hljs))
        inline = '<p>Call <code>f(<span class="comment">x</span>)</code> now.</p>'
        self.assertIn("f(x)", self.render(inline))
        # outside code the heuristics still apply
        self.assertEqual(self.render('<p>Text (<span class="comment-count">3</span>) here.</p>'), "Text here.")

    def test_item_holding_only_a_nested_list_has_no_empty_marker(self):
        self.assertEqual(self.render("<ul><li><ul><li>item</li><li>two</li></ul></li><li>three</li></ul>"),
                         "- item\n- two\n- three")
        self.assertEqual(self.render("<ul><li>one</li><li><ul><li>sub</li></ul></li><li>three</li></ul>"),
                         "- one\n  - sub\n- three")
        self.assertEqual(self.render("<ol><li><ol><li>a</li></ol></li><li>b</li></ol>"), "1. a\n2. b")

    def test_adjacent_links_are_separated(self):
        self.assertEqual(self.render('<p><a href="/a">One</a><a href="/b">Two</a> <a href="/c">Three</a></p>'),
                         "One Two Three")
        self.assertEqual(self.render('<div><a href="/a">One</a><a href="/b">Two</a></div>', links="inline"),
                         "[One](https://e.com/a) [Two](https://e.com/b)")
        self.assertEqual(self.render('<p>x<a href="/a">One</a>, y</p>'), "xOne, y")

    def test_definition_terms_get_one_colon_and_empty_terms_are_dropped(self):
        self.assertEqual(self.render("<dl><dt>Editor::</dt><dd>vim</dd><dt> </dt><dd>more</dd><dt>名前：</dt><dd>値</dd>"
                                     "<dt>Plain</dt><dd>text</dd></dl>"),
                         "Editor::\n  vim\n  more\n名前：\n  値\nPlain:\n  text")


if __name__ == "__main__":
    unittest.main()
