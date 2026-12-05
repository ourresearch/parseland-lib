"""The soup index (parseland_lib/soup_index.py, oxjob #2849) answers as BeautifulSoup does.

conftest.py runs every test in check mode, which compares each indexed answer with BeautifulSoup's own; these tests
cover the cases a reviewer found or that hang on a library version.
"""
from bs4 import BeautifulSoup

from parseland_lib import soup_index as _sx
from parseland_lib.legacy_parse_utils.strings import _makes_ascii_by_reference
from parseland_lib.parse import parse_page

TEMPLATE_PAGE = """<!DOCTYPE html>
<html><head><title>A study</title>
<link rel="canonical" href="https://www.auctoresonline.org/article/a-study">
</head><body>
<template id="t"><div class="article-details"><div class="u-list"><ul><li>John Smith<sup><a>1</a></sup></li>
<li>Mary Jones<sup><a>2*</a></sup></li></ul><p>1 Department of Surgery, University of Ghana, Accra, Ghana</p>
<p>2 Department of Medicine, University of Lagos, Lagos, Nigeria</p></div></div></template>
<div class="article-desc"><p>Some text here.</p></div><div class="u-list">out</div>
</body></html>"""


def test_select_follows_the_installed_soupsieve_on_template_contents():
    # Soup Sieve 4 leaves a <template>'s contents out of select(); 2.x matched them: the index answers as installed
    soup = BeautifulSoup(TEMPLATE_PAGE, "lxml")
    for css in ("div.u-list", "div.article-details div.u-list", "li", "template li", "p", "div:has(li)", "sup a"):
        assert [id(t) for t in _sx.select(soup, css)] == [id(t) for t in soup.select(css)], css
        assert _sx.select_one(soup, css) is soup.select_one(css), css
    template = soup.find("template")
    assert [id(t) for t in _sx.select(template, "li")] == [id(t) for t in template.select("li")]
    for css in ("template", "template#t", "body > template"):  # the template itself is in the document
        assert [id(t) for t in _sx.select(soup, css)] == [id(t) for t in soup.select(css)], css
    inner = soup.find("div", class_="article-details")  # a scope inside the template
    assert [id(t) for t in _sx.select(inner, "li")] == [id(t) for t in inner.select("li")]
    nested = BeautifulSoup("<template><div><template><b>x</b></template><b>y</b></div></template><b>z</b>", "lxml")
    for scope in (nested, nested.find("div")):
        assert [id(t) for t in _sx.select(scope, "b")] == [id(t) for t in scope.select("b")]


def test_entry_text_fast_read_needs_single_compound_selectors():
    # back_matter._entry_text_read matches _LITERATUM_NOT_TEXT on the entry in the page, the copy path on a detached
    # copy: they agree only while each selector is one compound (no combinator, no :root)
    from parseland_lib.back_matter import _LITERATUM_NOT_TEXT
    for part in _LITERATUM_NOT_TEXT.split(","):
        part = part.strip()
        assert part and not any(c in part for c in " >+~") and ":root" not in part, part


def test_page_with_a_template_parses():
    assert "error" not in parse_page(TEMPLATE_PAGE, "doi", "https://www.auctoresonline.org/article/a-study")


def test_markup_prints_as_str():
    pages = [TEMPLATE_PAGE,
             '<html><head><meta name="a" content="x &amp; y &lt;z&gt;"><script>if (a < b) {}</script></head>'
             '<body><p class="a b" data-x=\'"q"\'>café &nbsp; <br/><!-- note --><![CDATA[x]]></p></body></html>',
             "<p>no html element<b>bold</b></p>"]
    for page in pages:
        soup = BeautifulSoup(page, "lxml")
        assert _sx.markup(soup) == str(soup)
        for tag in soup.find_all(True):
            assert _sx.markup(tag) == str(tag)


def test_a_huge_character_reference_reads_like_any_other():
    # int() refuses a string of over 4,300 digits: such a reference must not end the parse
    page = ("<html><head></head><body><!-- &#" + "9" * 5000 + "; --><a href=\"/files/paper.pdf\">Download PDF</a>"
            "</body></html>")
    result = parse_page(page, "doi", "https://example.org/article/1")
    assert "error" not in result
    assert _makes_ascii_by_reference(b"&#" + b"9" * 5000 + b";") is True
    assert _makes_ascii_by_reference(b"&#" + b"0" * 5000 + b"233;") is False  # (e acute: non-ASCII)
    assert _makes_ascii_by_reference(b"&#x" + b"0" * 5000 + b"41;") is True  # ("A")
    assert _makes_ascii_by_reference(b"&#1114111;") is False
    assert _makes_ascii_by_reference(b"&#1114112;") is True


def test_one_page_caches_are_emptied_after_a_parse():
    from parseland_lib.legacy_parse_utils import strings
    parse_page("<html><body><p>" + "x" * 5000 + "</p></body></html>", "doi", "https://example.org/a")
    assert not _sx._CACHE
    assert _sx._PAGE_CACHES and all(not cache or cache == [None, {}] for cache, _ in _sx._PAGE_CACHES)
    assert strings._SHARED_TREE == [] and strings._ENCODED == []
