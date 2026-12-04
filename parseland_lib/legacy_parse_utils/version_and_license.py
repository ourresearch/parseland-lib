import json
import re
import unicodedata
from urllib.parse import unquote

from lxml import etree

from parseland_lib.legacy_parse_utils.pdf import get_pdf_in_meta, \
    trust_publisher_license, find_normalized_license, site_license_covers_articles, _host_in, _CC_SHORTHAND_RE, \
    encode_utf8_cached, encode_utf8_lower_cached, seed_utf8_cache
from parseland_lib.legacy_parse_utils.strings import normalized_strings_equal, \
    get_tree


# Site chrome, never the article's own licence statement: a site-wide "content of this site is licensed CC BY" footer
# turned paywalled pages into cc-by (scientific.net, crossref.org defunct-DOI page, 2026-09). Kept on SITE_LICENSE_HOSTS,
# whose footer licenses every article (pdf.py).
SITE_CHROME_FINDERS = [
    "//footer",
    "//nav",
    "//*[@role='contentinfo']",
    "//*[contains(concat(' ', normalize-space(@class), ' '), ' footer ')"
    " or contains(@class, 'footer-') or contains(@class, '-footer') or contains(@class, '_footer')"
    " or @id='footer' or starts-with(@id, 'footer') or contains(@id, '-footer') or contains(@id, '_footer')]",
]

_SITE_CHROME_XPATHS = (
    (None, etree.XPath("//footer")),
    (None, etree.XPath("//nav")),
    ("contentinfo", etree.XPath("//*[@role='contentinfo']")),
    (
        "footer",
        etree.XPath(
            "//*[(contains(@class, 'footer') and ("
            "contains(concat(' ', normalize-space(@class), ' '), ' footer ')"
            " or contains(@class, 'footer-') or contains(@class, '-footer') or contains(@class, '_footer')))"
            " or (contains(@id, 'footer') and ("
            "@id='footer' or starts-with(@id, 'footer') or contains(@id, '-footer') or contains(@id, '_footer')))]"
        ),
    ),
)

_LICENSE_BAD_SECTIONS = (
    ("view-pnas-featured", etree.XPath("//div[contains(@class, 'view-pnas-featured')]")),
    ("citation_reference", etree.XPath("//meta[contains(@name, 'citation_reference')]")),
    ("creative-commons-badge", etree.XPath("//script[contains(., 'creative-commons-badge')]")),
    (
        "embargo",
        etree.XPath(
            "//div[contains(@class, 'media') or contains(@class, 'license')]"
            "[contains(normalize-space(.), 'subscription basis')]"
            "[contains(., 'Accepted Manuscript')][contains(., 'embargo')]"
        ),
    ),
    (
        "open-source",
        etree.XPath(
            "//div[contains(@class, 'modal')][contains(normalize-space(.), 'uses the following open-source libraries')]"
        ),
    ),
    ("c-article-references__item", etree.XPath("//li[contains(@class, 'c-article-references__item')]")),
    ("c-article-footnote--listed__item", etree.XPath("//li[contains(@class, 'c-article-footnote--listed__item')]")),
    ("component-table-of-contents", etree.XPath("//div[contains(@class, 'component-table-of-contents')]")),
)

_TRANS_LOWER = bytes(range(256)).lower()
_HYBRID_LICENSE_PATTERNS = tuple(
    (req1.encode("ascii"), req2.encode("ascii"), req1, req2, re.compile(p, re.IGNORECASE))
    for req1, req2, p in (
        ("creativecommons", "/licenses/", r"(creativecommons.org/licenses/[a-z\-]+)"),
        ("which permits", "distributed under the terms ", r"distributed under the terms (.*) which permits"),
        ("which permits", "this is an open access article under the terms ", r"This is an open access article under the terms (.*) which permits"),
        ("where it is permissible", "this is an open-access article distributed under the terms ", r"This is an open-access article distributed under the terms (.*), where it is permissible"),
        ("which permits", "this is an open access article published under ", r"This is an open access article published under (.*) which permits"),
        ('<div class="openaccess-articleheadercontainer', "</div>", r'<div class="openAccess-articleHeaderContainer(.*?)</div>'),
        ("this article is published under the creative commons ", " licence", r"this article is published under the creative commons (.*) licence"),
        (", which permits ", "this work is licensed under a creative commons ", r"This work is licensed under a Creative Commons (.*), which permits "),
    )
)
_LICENSE_HINT_BYTES = (
    b"creativecommons",
    b"ccby",
    b"publicdomain",
    b"copyrightrestrictions",
    b"arxiv.org",
    b"koreanjpathol",
    b"elsevier.com/openaccess",
    b"pubs.acs.org/page/policy/authorchoice",
    b"open.canada.ca",
)
_HYBRID_EXTRA_HINT_BYTES = (
    b"whichpermits",
    b"whereitispermissible",
    b"openaccessarticleheadercontainer",
    b"which&nbsp;permits",
)
_CC_TAG_OR_WS_HINT = re.compile(rb'cc(?:[\t\n\r\x0b\x0c\x80-\xff]|<[^>]{0,80}>|&[a-z0-9#]+;)+by')
_CREATIVE_COMMONS_SPLIT_HINT = re.compile(rb'creative(?:[\t\n\r\x0b\x0c\x80-\xff]|<[^>]{0,80}>|&[a-z0-9#]+;)+commons')
_PUBLIC_DOMAIN_SPLIT_HINT = re.compile(rb'public(?:[\t\n\r\x0b\x0c\x80-\xff]|<[^>]{0,80}>|&[a-z0-9#]+;)+domain')
_COPY_RESTR_SPLIT_HINT = re.compile(rb'copyright(?:[\t\n\r\x0b\x0c\x80-\xff]|<[^>]{0,80}>|&[a-z0-9#]+;)+restrictions')


_RARE_LICENSE_HINT_BYTES = (
    b"arxiv.org",
    b"koreanjpathol",
    b"elsevier.com/openaccess",
    b"pubs.acs.org/page/policy/authorchoice",
    b"open.canada.ca",
)
_RAW_ENTITY_SPLIT_HINTS = (
    b"cc&",
    b"&nbsp;by",
    b"creative&",
    b"&nbsp;commons",
    b"public&",
    b"&nbsp;domain",
    b"which&nbsp;permits",
    b"creativecommons.org&#",
    b"licenses&#",
)


_CREATIVE_NEXT_RE = re.compile(rb'creative[\t\n\r\x0b\x0c\x80-\xff<&]')
_PUBLIC_NEXT_RE = re.compile(rb'public[\t\n\r\x0b\x0c\x80-\xff<&]')
_COPYRIGHT_NEXT_RE = re.compile(rb'copyright[\t\n\r\x0b\x0c\x80-\xff<&]')
_CC_NEXT_RE = re.compile(rb'cc[\t\n\r\x0b\x0c\x80-\xff<&]')


def _bytes_might_have_license_or_hybrid(b_norm, check_hybrid=True):
    if b"commons" in b_norm:
        if b"creativecommons" in b_norm:
            return True
        if b"creative" in b_norm and _CREATIVE_NEXT_RE.search(b_norm) is not None and _CREATIVE_COMMONS_SPLIT_HINT.search(b_norm) is not None:
            return True
    if b"ccby" in b_norm:
        return True
    if b"domain" in b_norm:
        if b"publicdomain" in b_norm:
            return True
        if b"public" in b_norm and _PUBLIC_NEXT_RE.search(b_norm) is not None and _PUBLIC_DOMAIN_SPLIT_HINT.search(b_norm) is not None:
            return True
    if b"restrictions" in b_norm:
        if b"copyrightrestrictions" in b_norm:
            return True
        if b"copyright" in b_norm and _COPYRIGHT_NEXT_RE.search(b_norm) is not None and _COPY_RESTR_SPLIT_HINT.search(b_norm) is not None:
            return True
    for h in _RARE_LICENSE_HINT_BYTES:
        if h in b_norm:
            return True
    if check_hybrid:
        if b"permits" in b_norm and (b"whichpermits" in b_norm or b"which&nbsp;permits" in b_norm):
            return True
        if b"whereitispermissible" in b_norm or b"openaccessarticleheadercontainer" in b_norm:
            return True
    if b"rightslink" in b_norm and (b"oa=" in b_norm or b"oa%3d" in b_norm or b"oa%253d" in b_norm):
        return True
    if b"__nuxt_data__" in b_norm and b'"licensetype"' in b_norm:
        return True
    if b"cc" in b_norm and b"by" in b_norm and _CC_NEXT_RE.search(b_norm) is not None and _CC_TAG_OR_WS_HINT.search(b_norm) is not None:
        return True
    return False


def page_might_have_license_or_hybrid(page, check_hybrid=True):
    """Conservative fast check: returns False ONLY when `license_search_text(page, ...)`
    is guaranteed to yield `find_normalized_license(...) is None` and (if `check_hybrid`)
    no `_HYBRID_LICENSE_PATTERNS` match."""
    if not page:
        return False
    if "\u0130" in page or "\u212a" in page:
        return True
    try:
        b_norm = page.encode("utf-8").translate(_TRANS_LOWER, b" -")
    except UnicodeEncodeError:
        return True
    return _bytes_might_have_license_or_hybrid(b_norm, check_hybrid=check_hybrid)


def soup_might_have_license_or_hybrid(soup, check_hybrid=True):
    """Like `page_might_have_license_or_hybrid`, but checks raw bytes directly on an
    unmutated `IndexedSoup` to avoid serializing `str(soup)` when no hints exist."""
    from parseland_lib.fast_soup import IndexedSoup
    if type(soup) is IndexedSoup:
        cached = soup._str_cache
        if cached is not None:
            return page_might_have_license_or_hybrid(cached, check_hybrid=check_hybrid)
        if not soup._has_inserts:
            hc = soup._lic_hint_cache
            if hc is not None:
                v = hc[1] if check_hybrid else hc[0]
                if v is not None:
                    return v
        b_norm = soup.raw_norm_bytes_if_safe()
        if b_norm is not None:
            res = _bytes_might_have_license_or_hybrid(b_norm, check_hybrid=check_hybrid)
            if not soup._has_inserts:
                hc = soup._lic_hint_cache
                if check_hybrid:
                    if not res:
                        soup._lic_hint_cache = (False, False)
                    else:
                        soup._lic_hint_cache = (hc[0] if hc is not None else None, True)
                else:
                    if res:
                        soup._lic_hint_cache = (True, True)
                    else:
                        soup._lic_hint_cache = (False, hc[1] if hc is not None else None)
            return res
    return page_might_have_license_or_hybrid(str(soup), check_hybrid=check_hybrid)
_ACCESS_OA_RE = re.compile(r"/accessOA.png", re.IGNORECASE | re.DOTALL)

# Where the page's own content is (#2239): HTML allows one <main> (or role="main") per page and never inside a
# <footer> or <nav>, so an element that holds it is not site chrome, whatever its tag or name says.
_MAIN_CONTENT = etree.XPath("//main | //*[@role='main'][not(self::nav or self::footer)]")


# A statement in site chrome that speaks of the page's article, not of the site (#2239, round 2): "This is an open
# access article distributed under ...", "This article is licensed under ...". Journals print it once, in the footer
# of every article page (4 dev pages, all labelled with that licence). The sentence is kept; the rest of the footer
# still goes. What stays chrome, on purpose:
# - "This work is licensed under ..." (the Creative Commons chooser's badge text, pasted into site footers, where "this
#   work" is the site): 26 dev pages whose label is no licence against 1 with one;
# - "All published work is licensed under ...", "<Journal> is licensed under ...", "content of this site ...": the
#   labels go both ways on the same wording (clausiuspress.com with a licence, an iMedPub journal without), so that
#   is a decision, not a rule. Decided for Open Journal Systems pages on 16 Nov 2026: _OJS_SUBJECT below.
# The licence must be named in the same sentence, so "Share this article" beside a site badge keeps nothing, and a
# condition ("if this article is published under ...") is not a statement.
_ARTICLE_STATEMENT = re.compile(
    r"\bthis\s+(?:is\s+an?\s+)?(?:open[\s\-]?access\s+)?article\s+"
    r"(?:(?:is\s+)?(?:licen[sc]ed|distributed|published|(?:made\s+)?available)\s+)?under"
    r"\b(?:[^.]|\.(?=\S)){0,300}", re.IGNORECASE)
_CONDITION_BEFORE = re.compile(r"\b(?:if|when|where|whether|unless)\s+$", re.IGNORECASE)
# One exact mention of a Creative Commons licence: its link, its full name (with its conditions or its version number)
# or its short name. The bare family name does not count: pages write "Creative Commons Attribution License (CC-By-NC)"
# over a by-nc link, and that names one licence, not two. Nor does a public-domain dedication: beside an article's
# licence it is about something else (the metadata).
_EXACT_LICENSE_MENTION = re.compile(
    r"creativecommons\.org/licenses/[a-z\-]+"
    r"|creative\s+commons\s+attribution"
    r"(?:(?:[\s\-]+(?:non[\s\-]*commercial|share[\s\-]*alike|non?[\s\-]*deriv\w*))+|\s+\d\.\d)"
    r"|" + _CC_SHORTHAND_RE.pattern, re.IGNORECASE)
_INLINE_TAGS = frozenset(('a', 'span', 'b', 'strong', 'i', 'em', 'u', 'small', 'font', 'sup', 'sub'))


# a Creative Commons badge names its licence in the picture's address: .../l/by-nc-sa/4.0/88x31.png
_LICENSE_BADGE = re.compile(r"(?:i\.creativecommons\.org|licensebuttons\.net)/l/(by(?:-[a-z]{2})*)/", re.IGNORECASE)


def _licenses_named(element):
    """The licences the element names exactly, in its text, its links and its licence badges together
    (find_normalized_license alone gives only the first by rank)."""
    named = " ".join([" ".join(element.itertext())] + [link.get('href') or '' for link in element.iter('a')])
    named_l = named.lower()
    if 'cc' in named_l or 'ommons' in named_l:
        licenses = {find_normalized_license(mention.group(0)) for mention in _EXACT_LICENSE_MENTION.finditer(named)}
    else:
        licenses = set()
    for image in element.iter('img'):
        src = image.get('src')
        if src and ('/l/' in src or '/L/' in src):
            if badge := _LICENSE_BADGE.search(src):
                licenses.add(find_normalized_license("cc-" + badge.group(1)))
    return licenses - {None}


def _article_statements(section):
    """The sentences in a site-chrome element that license the page's article itself (_ARTICLE_STATEMENT). Whether
    they stand is decided for the page's chrome as a whole (_clear_site_chrome): not when it names several licences.
    """
    text = " ".join(section.itertext())
    if 'rticle' not in text and 'RTICLE' not in text:
        return []  # nearly every nav and footer: skip the whitespace pass
    text = re.sub(r"\s+", " ", text)
    return [m.group(0) for m in _ARTICLE_STATEMENT.finditer(text)
            if find_normalized_license(m.group(0))
            and not _CONDITION_BEFORE.search(text, max(0, m.start() - 12), m.start())]


# An Open Journal Systems journal states its licence once, in the footer of every page (#2239, round 5; charter § 6,
# 16 Nov 2026 09:30: on OJS pages a footer statement that licenses the journal or its articles is the article's
# licence; it replaces the line of 13 Nov). #2267 read all 17,118 OJS pages whose licence a re-parse dropped: 94%
# carry a journal-wide Creative Commons statement in the footer, the journals' own copyright pages say the same, and
# most article PDFs state no licence, so the footer is the only statement there is.
# On an OJS page a statement in site chrome counts for the article when the statement itself names
# - the work ("This work is licensed under ...", the Creative Commons chooser's sentence and its translations:
#   "Ciptaan disebarluaskan di bawah Lisensi ...", "Esta obra está bajo una Licencia ..."),
# - the journal ("This journal is licensed ...", "Jurnal ini ...", or the journal's own title, short title or address
#   as the page's meta tags give them: "KONSTAN (Jurnal Fisika ...) is licensed under ..."), or
# - its articles ("All articles published in this journal are licensed ...", "Dergimizde yayımlanan makaleler ...").
# The licence must be named in the same sentence, after the subject. What does not count:
# - a bare "Licensed under ..." or a badge alone: it names nothing;
# - a statement about the site, its pages or its metadata, or a credit for an image, a theme or an icon set
#   (_NOT_THE_JOURNAL between the subject and the licence, or "the website of" before the subject): "The Jurnal
#   Tabarru' site and its metadata are licensed under CC BY-SA", "The content of this site is licensed ...", "Sabine's
#   Gull by A. Reago is licensed under CC BY";
# - a licence that covers only some of the journal's articles (_ONLY_SOME_ARTICLES): "after June 2018", an embargo;
# - chrome that names several different licences, in whichever blocks (_clear_site_chrome): a journal statement and
#   another licence's badge beside it ("<Journal> is licensed under ... ShareAlike" under a by-nc badge) do not say
#   which is the journal's.
# The article's own statement wins: the footer's is read only when the rest of the page names no licence and its
# text does not speak of Creative Commons at all, or says the footer's own licence in words (_says_in_words;
# page_potential_license_text).
# Round 6 (same charter line; the loop's dev pages whose stored licence round 5 still dropped): the content of the
# journals of a site of several journals ("El contenido de las Revistas de este sitio ..."); the journal's name
# without its accents, and from the journal's feed links where the page has no tags (an OJS 2 issue page);
# "NonDerivative" for "NoDerivatives". Still out, waiting for a decision: statements with no subject at all
# ("Utgiven av <publisher> | Open Access enligt CC-BY 4.0", "Excepto donde se indique ... se publica bajo ...").
_OJS_SUBJECT = re.compile(
    r"\b(?:this|the)\s+(?:work|journal|publication)\b|\bwork\s+is\s+(?:licen[sc]ed|distributed)\b"
    r"|\b(?:all|the|these|our|published)\s+(?:of\s+)?(?:the\s+)?(?:published\s+)?"
    r"(?:articles|papers|manuscripts|works?)\b"
    r"|\barticles\s+(?:published|in)\b|\bjournal\s+(?:content|papers|articles)\b|\bopen[\s\-]?access\s+journal\b"
    r"|\bcontents?\s+of\s+(?:this|the)\s+journal\b"
    # Indonesian and Malay
    r"|\b(?:jurnal|karya|ciptaan|artikel|tulisan|naskah)\s+ini\b"
    r"|\b(?:ciptaan|jurnal|karya)\s+(?:ini\s+)?di(?:sebarluaskan|lisensikan)\b"
    r"|\b(?:semua|seluruh)\s+artikel\b|\bartikel\s+(?:dalam|pada|di)\s+jurnal\b"
    # Spanish and Portuguese
    r"|\best[ae]\s+(?:obra|trabajo|trabalho|revista|publicaci[oó]n|peri[oó]dico)\b"
    # "el contenido de la revista", and of every journal of the site: "el contenido de las revistas de este sitio"
    # (round 6: a site of several journals licenses the content of its journals, which is not the site's own content;
    # "el contenido de este sitio" names no journal). Before "los contenidos", which would end the subject too early.
    r"|\b(?:(?:el|los|o|os)\s+)?conte(?:ni|[uú])dos?\s+d(?:[eoa]s?|el|est[ea]s?|ess[ea]s?)\s+(?:(?:la|esta)s?\s+)?"
    r"(?:revistas?|peri[oó]dicos?)\b(?:\s+de\s+este\s+(?:sitio|portal)\b|\s+deste\s+(?:site|s[ií]tio|portal)\b)?"
    r"|\b(?:los|os)\s+(?:art[ií]culos|artigos|trabajos|trabalhos|contenidos|conte[uú]dos)\b"
    # French, Italian, German, Turkish
    r"|\bce(?:tte|\(tte\))?\s+(?:œuvre|oeuvre|revue|travail)\b|\bles\s+articles\b|\bquest['’]\s?opera\b"
    r"|\bquesta\s+(?:opera|rivista)\b|\bdieses\s+werk\b|\bdiese\s+zeitschrift\b"
    r"|\bbu\s+(?:eser|çalışma|dergi)\b|\byay[ıi][mn]lanan\s+makaleler\b"
    # Arabic, Russian, Ukrainian: "this work", "this journal" (round 8: Ukrainian "цей твір", "ця робота"; the class
    # [яей] took one letter, so "цей" never matched)
    r"|هذا\s+(?:العمل|المصنف)|هذه\s+المجلة|\bэто\s+произведение\b|\bц(?:ей|я|е)\s+(?:робота|твір|журнал)\b"
    # Persian: "this journal", "this work" (Sinaweb and OJS journals in Iran; round 8)
    r"|این\s+(?:نشریه|مجله|اثر)"
    # "Articles are published under ..." (round 8)
    r"|\barticles\s+(?:are|is)\s+(?:published|licen[sc]ed|distributed)\b"
    # Russian and Polish: the journal's materials, the journal, its articles (round 7)
    r"|\bматериалы\s+журнала\b|\bстатьи\s+журнала\b|\bвсе\s+статьи\b|\bczasopism[oa]\b|\bartyku[łl]y\b",
    re.IGNORECASE)
# Off Open Journal Systems (#2239, round 7; charter § 6, 17 Nov 2026 08:20, rule 2): a footer sentence counts when it
# names the journal, its articles or its materials, on any host ("This is an open access journal, is following CC-BY
# license"; "Материалы журнала доступны по лицензии ..."; "Czasopismo jest udostępnione ... (CC-BY-NC-ND)"; "<Journal>
# is licensed under ..."). Not "this work" or "this publication", in any language (rule 3: off OJS the Creative
# Commons chooser's "This work is licensed under ..." is the site's, f77943e): _OJS_SUBJECT without those.
_JOURNAL_SUBJECT = re.compile(
    r"\b(?:this|the)\s+journal\b"
    r"|\b(?:all|the|these|our|published)\s+(?:of\s+)?(?:the\s+)?(?:published\s+)?(?:articles|papers|manuscripts)\b"
    r"|\barticles\s+(?:published|in)\b|\bjournal\s+(?:content|papers|articles|materials)\b|\bopen[\s\-]?access\s+journal\b"
    r"|\b(?:contents?|materials?)\s+of\s+(?:this|the)\s+journal\b|\bmaterials\s+published\s+in\b"
    r"|\bjurnal\s+ini\b|\b(?:semua|seluruh)\s+artikel\b|\bartikel\s+(?:dalam|pada|di)\s+jurnal\b"
    r"|\best[ae]\s+(?:revista|peri[oó]dico)\b"
    r"|\b(?:(?:el|los|o|os)\s+)?conte(?:ni|[uú])dos?\s+d(?:[eoa]s?|el|est[ea]s?|ess[ea]s?)\s+(?:(?:la|esta)s?\s+)?"
    r"(?:revistas?|peri[oó]dicos?)\b(?:\s+de\s+este\s+(?:sitio|portal)\b|\s+deste\s+(?:site|s[ií]tio|portal)\b)?"
    r"|\b(?:los|os)\s+(?:art[ií]culos|artigos)\b"
    r"|\bcette\s+revue\b|\bles\s+articles\b|\bquesta\s+rivista\b|\bdiese\s+zeitschrift\b"
    r"|\bbu\s+dergi\b|\byay[ıi][mn]lanan\s+makaleler\b|هذه\s+المجلة|\bц(?:ей|я)\s+журнал\b"
    r"|\bматериалы\s+журнала\b|\bстатьи\s+журнала\b|\bвсе\s+статьи\b|\bczasopism[oa]\b|\bartyku[łl]y\b"
    # round 8: Persian "this journal" (Sinaweb: "این نشریه تحت مجوز ... می باشد"); "Articles are published under ...";
    # a conference's own materials, "All LREC proceedings (...) are licenced under ..."
    r"|این\s+(?:نشریه|مجله)|\barticles\s+(?:are|is)\s+(?:published|licen[sc]ed|distributed)\b"
    r"|\ball\s+(?:[\w\-]+\s+){0,2}?proceedings\b",
    re.IGNORECASE)
_NOT_THE_JOURNAL_WORDS = (
    r"\b(?:web|websites?|webpages?|sites?|sitios?|sítios?|situs|laman|portal|platform|plataforma|pages?|p[aá]ginas?"
    r"|metadat\w*|metadad\w*|themes?|templates?|plugins?|software|logos?|images?|imagen|imagem|photos?|fotos?"
    r"|pictures?|gambar|icons?|fonts?|cover|banner|design|map)\b")
_NOT_THE_JOURNAL = re.compile(_NOT_THE_JOURNAL_WORDS, re.IGNORECASE)
# ... or just before the subject: "The website of this journal is licensed under ..."
_OF_THE_SUBJECT = re.compile(
    _NOT_THE_JOURNAL_WORDS + r"\s+(?:of|for|on|de|del|da|do|dari)\s+(?:the\s+)?$", re.IGNORECASE)
_ONLY_SOME_ARTICLES = re.compile(
    r"\bembargo|\b(?:after|since|from|until|before|prior\s+to|starting|beginning|as\s+of|between|desde|a\s+partir\s+de"
    r"|hasta|antes\s+de|ap[oó]s|at[eé]|sejak|mulai|sebelum|setelah)\b[^.]{0,30}?\b(?:19|20)\d\d\b", re.IGNORECASE)
# where a statement's licence starts: the family name, a licence link or a short name
_LICENSE_START = re.compile(r"creative\s*commons|" + _CC_SHORTHAND_RE.pattern, re.IGNORECASE)
_LICENSE_HINT = re.compile(r"ommons|(?<![A-Za-z0-9])CC[\s\-]*BY", re.IGNORECASE)
_LICENSING_WORD = re.compile(
    r"licen[sc]|lisensi|lisans|licença|lizenz|distribu|disebarluaskan|publi|under|bajo|\bsob\b|bawah|below|operates"
    r"|adopt|adot|terms|رخص|enligt|unter|лиценз|доступн|udost", re.IGNORECASE)
# On OJS a licence line with no subject counts too (#2239, round 7; charter § 6, 17 Nov 2026 08:20, rule 1): the footer
# is the journal's or its portal's own statement ("Utgiven av <publisher> | Open Access enligt Creative Commons CC-BY
# 4.0", publicera.kb.se; "Excepto donde se indique explícitamente se publica bajo la siguiente licencia ...", a portal
# of journals; "Published by <publisher> under the terms of ..."; "Licensed under ..."). _licence_lines reads them:
# - the line licenses: a licensing word before the licence (_LINE_VERB);
# - with no subject of its own: no subject in words (_OJS_SUBJECT) in its sentence, and nothing "is/are licensed"
#   before the licence ("Sabine's Gull by A. Reago is licensed under ...", "<another journal> is licensed under ..."
#   name something else; _HAS_OWN_SUBJECT);
# - not about something else: no word for the site, its pages or metadata, a theme, the software, a picture or an icon
#   anywhere in its sentence (_NOT_THE_JOURNAL), no condition, no date range;
# - not a badge: the licence is named in the text, not only in a link's or a picture's address.
# Two licences in the chrome still license nothing (_clear_site_chrome).
# (verbs and prepositions only: the licence's own name, "Licença Creative Commons ..." beside a badge, says nothing;
# round 8: Italian "È edita da <press> ed è distribuita con Licenza ...", ojs.unica.it)
_LINE_VERB = re.compile(
    r"\b(?:licen[sc]ed|licen[sc]iad[oa]s?|licenziat[oaie]|lizenziert|\w*lisensikan|lisansl\w*|distributed"
    r"|distribu[ií]d[oa]s?|distribu[ée]e?s?|distribuit[oaie]|published|publica|publican|publicad[oa]s?|pubblicat[oaie]"
    r"|under|bajo|sob|unter|sous|enligt|bawah|terms|t[ée]rminos|termos|available|disponibles?|dispon[ií]ve(?:l|is))\b",
    re.IGNORECASE)
_HAS_OWN_SUBJECT = re.compile(
    r"[^\W_]\S*\s+(?:is|are|was|were|has\s+been|have\s+been|est[aá]n?|es|son|é|são|ist|sind|est|sont|jest|s[aą])\s",
    re.IGNORECASE)
_CONDITION_WORD = re.compile(r"\b(?:if|when|whether|unless|wenn|falls)\b", re.IGNORECASE)
# a line that starts with its verb after a full stop in the same block: the full stop ended an abbreviation, and the
# subject is before it ("... Hybrid Access Journals by Journal Press Inc. is licensed under ...")
_STARTS_WITH_VERB = re.compile(
    r"\s*(?:is|are|was|were|has\s+been|have\s+been|est[aá]n?|es|son|é|são|ist|sind|est|sont|jest|s[aą])\s",
    re.IGNORECASE)
_ADDRESS = re.compile(r"https?://\S*|\b[\w\-]+(?:\.[\w\-]+)+/\S*")
_OTHER_WORD = re.compile(r"[^\W\d_]{3,}")
_FLOW_TAGS = _INLINE_TAGS | {'br', 'img'}
_SENTENCE_FROM = re.compile(r"(?:[^.]|\.(?=\S)){0,300}")
_JOURNAL_NAME_TAGS = ('citation_journal_title', 'citation_journal_abbrev', 'dc.source', 'dc.source.uri')
# what an address ends with, or a title starts with, that names no journal
_NO_NAME = frozenset(('journal', 'journals', 'jurnal', 'revista', 'home', 'index', 'index.php', 'ojs', 'main',
                      'article', 'articles', 'issue', 'about'))
# PKP's software for books and preprints shares OJS's templates (is_ojs_page is true for both); a press's or a
# preprint server's footer is not a journal's
_OTHER_PKP_SOFTWARE = re.compile(r"open\s+(?:monograph\s+press|preprint\s+systems)", re.IGNORECASE)


# A journal named by its title in words where the page has no journal meta tags (round 8; rule 2: Drupal journal sites,
# "The Technology Innovation Management Review is published under a ...", "GSC Advanced Research and Reviews (GSCARR)
# is licensed under a ..."): a run of capitalised words, directly before "is published/licensed/distributed under",
# that holds a word only a periodical's title holds (_JOURNAL_WORD). Never after "by" (a credit: "<theme> by <name>"),
# and a lower-case word ends the run ("The Journal of X website is licensed ...": the website).
_TITLE_TOKEN = r"(?:[A-Z][\w’'\-]*|\([A-Z][\w\-]*\)|of|and|for|in|on|the|&|de|y|e)"
_JOURNAL_TITLE_LICENSED = re.compile(
    r"(?<![\w.’'])(?<!\bby\s)[A-Z][\w’'\-]*(?:\s+" + _TITLE_TOKEN + r"){1,12}"
    r"(?=\s+is\s+(?:published|licen[sc]ed|distributed)\s+under\b)")
_JOURNAL_WORD = re.compile(r"\b(?:Journal|Review|Reviews|Revista|Annals|Bulletin|Quarterly|Transactions|Letters"
                           r"|Proceedings|Magazine|Archives|Jurnal|Zeitschrift|Rivista|Revue)\b")
# A statement cut in two by markup (round 8: "<p>by INKLUSI: Journal of Disability Studies is licensed under a</p>
# <p><a ...>Creative Commons Attribution-NonCommercial 4.0 International License</a></p>"): a block that ends on its
# licensing preposition goes on in the next block.
_ENDS_UNDER = re.compile(
    r"\b(?:under|bajo|sob|unter|sous|enligt|bawah|terms\s+of)"
    r"(?:\s+(?:a|an|the|una?|uma?|la|el|einer?|der|une?))?\s*$", re.IGNORECASE)


def _fold(text):
    """The text without its Latin accents, character for character, so positions in it are positions in `text`: a
    footer in English names "Agronomía Mesoamericana" as "Agronomia Mesoamericana" (#2239, round 6)."""
    if text.isascii():
        return text
    return "".join(base if ord(c) > 127 and (base := unicodedata.normalize('NFD', c)[0]).isascii() else c
                   for c in text)


# the feeds OJS's web feed plugin lists in the head of every page of a journal:
#   <link rel="alternate" type="application/atom+xml" title="<journal> (atom+xml)"
#         href="<the journal's address>/gateway/plugin/WebFeedGatewayPlugin/atom">
_OJS_FEED = re.compile(r"^(https?://.+?)/gateway/plugin/WebFeedGatewayPlugin/", re.IGNORECASE)
_FEED_KIND = re.compile(r"\s*\((?:atom|rss|rdf)\+xml\)\s*$", re.IGNORECASE)


# A journal whose tags give its title only in another script names itself in English in its footer: Sinaweb's
# "Literary Text Research is licensed under ..." on the pages of "متن پژوهی ادبی", "Amirkabir Journal of Civil
# Engineering is licensed under ..." on "نشریه مهندسی عمران امیرکبیر" (#2239, round 7; the charter's rule 2 names
# these footers, labelled with the licence on 2 of 2 pages). Then a title in Latin capitals, two words or more, directly
# before "is licensed under", is the journal's: never "This ...", "The ...", a site's or an author's ("... by Name").
_LATIN_TITLE_LICENSED = (
    r"(?-i:(?<![\w.])(?<!\bby\s)(?!(?:This|The|All|Our|Content|Site|Website|Except|Unless|Copyright|Licensed)\b)"
    r"[A-Z][a-z]+(?:\s+(?:of|and|for|in|on|&|[A-Z][a-z]+)){1,9})(?=\s+is\s+licen[sc]ed\s+under\b)")


def _journal_names(tree, ojs=True):
    """A pattern for the journal's own names on an OJS page, from the meta tags OJS writes, the page's title and the
    journal's feed links: its title, its short title, the short name a title starts with ("KOVALEN: Jurnal Riset
    Kimia", "KONSTAN (Jurnal Fisika ...)"), its address and the address's last part (".../index.php/JKKI"). The names
    are without their accents, for a text read through _fold. None when the page gives none; False when the page is
    not a journal's at all.
    Off OJS (`ojs` false; round 7) only the journal's title and short title in the meta tags count: another site's
    title ("<post> | <blog>") and addresses name the site, not a journal; and when those tags give no title in Latin
    letters, a Latin title before "is licensed under" (_LATIN_TITLE_LICENSED)."""
    patterns, titles = set(), []

    def add(name):
        words = re.findall(r"\w+", _fold(name))
        if len("".join(words)) >= 3 and name.strip().lower() not in _NO_NAME:
            patterns.add(r"(?<!\w)" + r"[\W_]+".join(map(re.escape, words)) + r"(?!\w)")

    def add_title(title):
        add(title)
        add(re.split(r":|\s\(|\s[-–—]\s", title, maxsplit=1)[0])

    def add_address(url):
        address = re.sub(r"^https?://(?:www\.)?|/(?:index)?/?$", "", url, flags=re.IGNORECASE)
        if '/' in address:  # a journal's address on its site, never a bare host
            patterns.add(re.escape(address))
            add(address.rsplit('/', 1)[1])

    for meta in tree.iter('meta'):
        name, content = (meta.get('name') or '').lower(), (meta.get('content') or '').strip()
        if name == 'generator' and _OTHER_PKP_SOFTWARE.match(content):
            return False
        if name not in _JOURNAL_NAME_TAGS:
            continue
        if re.match(r"https?://", content, re.IGNORECASE):
            if ojs:
                add_address(content)
        else:
            add_title(content)
            titles.append(content)
    if not ojs:
        if patterns and not any(re.search(r"[A-Za-z]", title) for title in titles):
            patterns.add(_LATIN_TITLE_LICENSED)  # the tags name the journal only in another script
        return re.compile("|".join(sorted(patterns)), re.IGNORECASE) if patterns else None
    title = tree.findtext('.//title') or ''
    if '|' in title:  # OJS titles its pages "<article or issue> | <journal>"; an issue page has no other name
        add(title.rsplit('|', 1)[1])
    # An OJS 2 issue page has neither the tags nor the journal in its title ("Vol 5, No 1 (2017)"): its head still
    # lists the journal's own feeds (round 6). A site of several journals lists its own at .../index.php/index, which
    # names no journal.
    for link in tree.iter('link'):
        feed = _OJS_FEED.match((link.get('href') or '').strip())
        if feed and feed.group(1).rsplit('/', 1)[1].lower() not in _NO_NAME:
            add_address(feed.group(1))
            add_title(_FEED_KIND.sub('', link.get('title') or ''))
    return re.compile("|".join(sorted(patterns)), re.IGNORECASE) if patterns else None


def _flow_text(element):
    """An element's own running text: its text and that of its inline markup, with the address of each Creative Commons
    licence link on both sides of the link's text (the text may end the sentence, or start the statement). A
    block-level child ends the sentence; its text is its own."""
    parts = []

    def walk(node):
        parts.append(node.text or '')
        for child in node:
            if isinstance(child.tag, str) and child.tag in _FLOW_TAGS:
                href = child.get('href') if child.tag == 'a' else None
                href = f" {href.strip()} " if href and 'creativecommons.org/licenses/' in href else ''
                parts.append(href or (' ' if child.tag == 'br' else ''))  # a line break parts two words
                walk(child)
                parts.append(href)
            elif isinstance(child.tag, str):
                parts.append(' . ')
            parts.append(child.tail or '')

    walk(element)
    return "".join(parts)


def _journal_statements(section, names, ojs=True):
    """The sentences in a site-chrome element of an OJS page that license the work, the journal or its articles
    (_OJS_SUBJECT, or one of the journal's own `names`), each with its licence link's address; and its licence lines
    with no subject (_licence_lines).
    Off OJS (`ojs` false; round 7, rule 2): only sentences that name the journal, its articles or its materials
    (_JOURNAL_SUBJECT, or the journal's title from the meta tags), in words: the licence named in the text, and after a
    journal's title a licensing word ("<Journal>: <badge>" is a badge). `names`: _journal_names, or a function that
    returns it (read only for a section that names a licence)."""
    if not _LICENSE_HINT.search(" ".join(section.itertext())) and not any(
            'creativecommons.org/licenses/' in (link.get('href') or '') for link in section.iter('a')):
        return []  # nearly every nav and footer
    if callable(names):
        names = names()
    if names is False:
        return []  # a press's or a preprint server's page
    statements = []
    for element in section.iter(tag=etree.Element):
        if (element.tag in _FLOW_TAGS and element is not section) or element.tag in ('script', 'style'):
            continue  # inline markup is read with its block
        text = _flow_text(element)
        following = element.getnext()
        if following is not None and isinstance(following.tag, str) and following.tag not in _FLOW_TAGS \
                and _ENDS_UNDER.search(text):
            text = f"{text} {_flow_text(following)}"  # the statement goes on in the next block (round 8)
        if not _LICENSE_HINT.search(text):
            continue
        text = re.sub(r"\s+", " ", text)
        found = len(statements)
        subjects = [(subject, False) for subject in (_OJS_SUBJECT if ojs else _JOURNAL_SUBJECT).finditer(text)] + [
            (subject, True) for subject in (names.finditer(_fold(text)) if names else ())]
        if not ojs and not names and 'under' in text:  # off OJS, the journal's title in words where no tag names it
            subjects += [(subject, True) for subject in _JOURNAL_TITLE_LICENSED.finditer(text)
                         if _JOURNAL_WORD.search(subject.group(0))]
        block = []  # the licences the block itself names, read once and only when needed
        for subject, is_name in subjects:
            # the subject, and the rest of its sentence (a name may hold a full stop: "Rilce. Revista de ...")
            # (cut from `text`: a name is found in the text without its accents, at the same place)
            statement = text[subject.start():subject.end()] + _SENTENCE_FROM.match(text, subject.end()).group(0)
            statement = _with_block_licence(statement, element, block)
            subject_end = subject.end() - subject.start()
            license_start = _LICENSE_START.search(statement, subject_end)
            if not license_start or not (find_normalized_license(statement) or '').startswith('cc-by'):
                continue
            # The journal's name is followed by the statement at once ("<Journal> (e-ISSN ...) by <publisher> is
            # licensed under", "<Journal>: <badge>"), never by an address and some other statement, nor by other
            # words and a badge ("View <Journal> Stats <badge>").
            between = re.sub(r"https?://\S*", " ", statement[subject_end:license_start.start()])
            if license_start.start() - subject_end > (120 if is_name else 200) or (
                    is_name and not _LICENSING_WORD.search(between) and (_OTHER_WORD.search(between) or not ojs)):
                continue
            # off OJS the licence is named in words, never by a badge or a link's address alone
            if not ojs and not _LICENSE_START.search(_ADDRESS.sub(" ", statement), subject_end):
                continue
            # (a subject in words is searched after its end: "las revistas de este sitio" are journals, not a site)
            if _NOT_THE_JOURNAL.search(statement, 0 if is_name else subject_end, license_start.start()) \
                    or _ONLY_SOME_ARTICLES.search(statement) \
                    or _CONDITION_BEFORE.search(text, max(0, subject.start() - 12), subject.start()) \
                    or _OF_THE_SUBJECT.search(text, max(0, subject.start() - 30), subject.start()):
                continue
            statements.append(statement)
        if ojs and len(statements) == found:
            statements.extend(_licence_lines(text))
    return statements


def _with_block_licence(statement, element, block):
    """A statement that names Creative Commons in words this reader cannot read ("Este trabalho está licenciado sob uma
    Licença Creative Commons Atribuição 4.0 Internacional", its badge link before it, the address after "visite:")
    with the address of the one licence its block names, when the words spell that licence's terms (_TERMS_IN_WORDS:
    English, Spanish, Portuguese); otherwise the statement as it is (round 8). `block`: a list that keeps the block's
    licences once read."""
    if find_normalized_license(statement) or not _CREATIVE_COMMONS.search(statement):
        return statement
    if not block:
        block.append(_licenses_named(element))
    if len(block[0]) != 1:
        return statement  # none, or several: the words do not say which
    license = next(iter(block[0]))
    if 'cc-' + "".join(term for term, words in _TERMS_IN_WORDS if words.search(statement)) != license:
        return statement
    return f"{statement} https://creativecommons.org/licenses/{license[3:]}/"


def _licence_lines(text):
    """An OJS footer block's licence lines with no subject of their own (round 7, rule 1: see _LINE_VERB), each its
    sentence from its start to its end."""
    lines, read = [], set()
    for license_start in _LICENSE_START.finditer(text):
        start = text.rfind('. ', 0, license_start.start()) + 1
        if start in read:
            continue  # the same sentence
        read.add(start)
        sentence = text[start:license_start.start()] + _SENTENCE_FROM.match(text, license_start.start()).group(0)
        words = _ADDRESS.sub(" ", sentence)  # the licence named in words: never only by an address (a badge)
        named = _LICENSE_START.search(words)
        if not named or not (find_normalized_license(sentence) or '').startswith('cc-by'):
            continue
        before = words[:named.start()]  # what the line says before it names the licence
        if not _LINE_VERB.search(before) \
                or _HAS_OWN_SUBJECT.search(before) \
                or (start and _STARTS_WITH_VERB.match(before)) \
                or _OJS_SUBJECT.search(sentence) \
                or _NOT_THE_JOURNAL.search(words) \
                or _ONLY_SOME_ARTICLES.search(sentence) \
                or _CONDITION_WORD.search(before):
            continue
        lines.append(sentence.strip())
    return lines


_CREATIVE_COMMONS = re.compile(r"creative\s*commons", re.IGNORECASE)


def _speaks_of_creative_commons(tree):
    """True when the page's visible text names Creative Commons (an address, an alt text or a script does not)."""
    visible = []
    for element in tree.iter():
        if isinstance(element.tag, str) and element.tag not in ('script', 'style') and element.text:
            visible.append(element.text)
        if element.tail:
            visible.append(element.tail)
    return _CREATIVE_COMMONS.search(" ".join(visible)) is not None


# A licence's terms in words, as an article's copyright block spells them where it names no licence this reader can
# read (#2239, round 6): PKP's default notice in translation, "with the work registered under the attribution,
# non-commercial and no-derivative license from Creative Commons" (revistas.ucr.ac.cr), "con el trabajo registrado
# con la licencia de atribución de Creative Commons". English, Spanish and Portuguese.
_TERMS_IN_WORDS = (
    ('by', re.compile(r"attribution|atribuci[oó]n|reconocimiento|atribui[cç][aã]o", re.IGNORECASE)),
    ('-nc', re.compile(r"non?[\s\-]*com+ercial|n[aã]o[\s\-]*comercial", re.IGNORECASE)),
    ('-nd', re.compile(r"non?[\s\-]*deriv|sin[\s\-]*(?:obras?[\s\-]*)?deriva|sem[\s\-]*deriva", re.IGNORECASE)),
    ('-sa', re.compile(r"share[\s\-]*alike|compartir[\s\-]*igual|compartilha[\s\-]*igual", re.IGNORECASE)),
)


def _says_in_words(tree, license):
    """True when every sentence of the page that speaks of Creative Commons spells the terms of `license`, and no
    others, in words. Such a sentence is never read as a licence on its own: it only lets the journal's footer
    statement of the same licence stand (page_potential_license_text)."""
    for element in tree.iter(tag=etree.Element):
        if element.tag in _FLOW_TAGS or element.tag in ('script', 'style'):
            continue  # inline markup is read with its block
        text = _flow_text(element)
        if not _CREATIVE_COMMONS.search(text):
            continue
        text = re.sub(r"\s+", " ", text)
        for mention in _CREATIVE_COMMONS.finditer(text):
            end = text.find('. ', mention.end())
            sentence = text[text.rfind('. ', 0, mention.start()) + 1:len(text) if end < 0 else end]
            terms = [term for term, words in _TERMS_IN_WORDS if words.search(sentence)]
            if 'cc-' + "".join(terms) != license:  # also when it spells none, or both -nd and -sa
                return False
    return True


def _clear_all_but_main(element, mains, holders):
    """Clear what a <nav> or <footer> holds beside the page's main content; True when anything went."""
    cleared = False
    for child in element.iterchildren(tag=etree.Element):
        if child in mains:
            continue
        if child in holders:
            cleared |= _clear_all_but_main(child, mains, holders)
        else:
            child.clear()
            cleared = True
    return cleared


# class="article-footer", "article__footer", "articleFooter": the article's footer by the page's own naming
_ARTICLE_OWN_FOOTER = re.compile(r"(?:^|\s)article[\w\-]*footer", re.IGNORECASE)
# <div id="not-footer">: a sticky-footer layout's wrapper of everything that is NOT the footer (Atmire's Open Repository
# theme wraps the whole item page in it; round 8). The finders' "-footer" matched it and cleared the item's own licence.
_NOT_FOOTER = re.compile(r"(?:^|\s)no[nt]?[\-_]footer(?:\s|$)", re.IGNORECASE)


def _clear_site_chrome(tree, journal_statements=None, ojs=True, page=None):
    """Clear the page's site chrome (SITE_CHROME_FINDERS), except chrome that holds the page; True when anything went.
    `journal_statements`: a list that takes the journal's own licence statements found in the cleared chrome
    (_journal_statements: on an Open Journal Systems page when `ojs`, by the narrower rule for other sites when not);
    they are not left in the tree.

    Site chrome that holds the page is not chrome (#2239, phase 2). The finders also match elements that wrap the
    WHOLE page, and the article's own licence went with them: arXiv's abstract pages sit in
    <div class="flex-wrap-footer"> (a sticky-footer layout), WordPress themes put footer options in the <body> class,
    and DSpace JSPUI leaves a <div> open in its header <nav>, so the parser ignores </nav> and the nav swallows <main>
    and all that follows (36 of 875 sampled pages whose stored licence the re-parse dropped; arXiv 32). So <html>,
    <body> and any element that holds the page's <main> are never cleared whole:
    - a wrapper that only has a footer-like name stays, and the real <footer>, <nav> and footer-named elements inside
      it still go, because the same finders match them on their own;
    - a real <nav>, <footer> or role=contentinfo that swallowed <main> loses everything but <main>: its own menu
      items are still chrome.
    Only structure counts. The share of the page's text an element holds, an <h1> or an <article> in it are not
    evidence of content: on short and paywalled pages the site footer is most of the text (sampled pages: an OJS
    footer with 70% of the page's visible text, another repository's with 85%, DOAJ's with 40%, OpenGrey's with
    40-60% once its inline scripts count), and site navs and footers carry <h1> logos and <article> teasers (PLOS,
    APS, Frontiers, Erudit). Sparing those would bring back the site-footer licences this rule exists to keep out.

    Round 2 (#2239), the same structure read the other way, and one wording rule:
    - a footer-named element the page itself names as the ARTICLE's, inside an <article>, is that article's own
      (<article class="article-body">...<footer class="article-footer"> with its licence line): it stays. Both are
      needed. Where it sits is not enough: doi.org's pages and some OJS themes put the SITE footer inside <main>,
      doi.org's "not found" page even inside <main><article> (5 gold pages took the site's licence when position
      alone counted);
    - a cleared element keeps the sentences that license the page's article itself (_ARTICLE_STATEMENT), as plain text.
    """
    mains = set(_MAIN_CONTENT(tree))
    holders = {ancestor for main in mains for ancestor in main.iterancestors()}
    cleared = False
    known = []

    def names():  # read once, and only for chrome that names a licence: most pages have none
        if not known:
            known.append(_journal_names(tree, ojs))
        return known[0]
    named, kept = set(), []  # the licences the cleared chrome names; the article statements left in it
    for marker, xpath in _SITE_CHROME_XPATHS:
        if marker is not None and page is not None and marker not in page:
            continue
        for section in xpath(tree):
            if section in mains or section.tag in ('html', 'body') \
                    or _NOT_FOOTER.search(f"{section.get('id') or ''} {section.get('class') or ''}"):
                continue  # <main class="has-footer">, <body class="ast-footer-overlay">: the content itself
            if _ARTICLE_OWN_FOOTER.search(section.get('class') or '') \
                    and next(section.iterancestors('article'), None) is not None:
                continue  # <article> ... <footer class="article-footer">: the article's own footer
            if section not in holders:
                if section.getroottree().getroot() is not tree:
                    continue  # already gone with an enclosing element cleared earlier in this pass
                statements = _article_statements(section)
                if journal_statements is not None:
                    journal_statements.extend(_journal_statements(section, names, ojs))
                named |= _licenses_named(section)
                section.clear()
                for statement in statements:
                    kept.append(etree.SubElement(section, 'p'))
                    kept[-1].text = statement
                cleared = True
            elif section.tag in ('nav', 'footer') or section.get('role') == 'contentinfo':
                cleared |= _clear_all_but_main(section, mains, holders)
    # Chrome that names different licences does not say which one is the article's: nothing in it counts, whether or
    # not each mention has a subject and whichever block each sits in (charter § 6, 16 Nov 2026). An OJS theme prints
    # "This is an open-access article distributed under ... Attribution-NonCommercial-ShareAlike ... Licensed under
    # <CC BY badge> a Creative Commons Attribution 4.0 International License" on every page of every journal that
    # uses it, whatever the journal's licence; learning-gate.com prints the two in two blocks (gold v1.4: none).
    if len(named) > 1:
        for statement in kept:
            if statement.getparent() is not None:
                statement.getparent().remove(statement)
    # ... and the journal's statements must agree with it and with each other (a statement may name its licence
    # loosely: "Creative Commons Attribution License" beside a by-nc badge)
    if journal_statements and len(named | set(map(find_normalized_license, journal_statements))) != 1:
        del journal_statements[:]
    return cleared


# A RightsLink permissions link names the licence of ONE article, the one in its contentID (#2239, round 2):
#   /servlet/linkout?type=rightslinkReprints&url=...%26contentID%3D10.1080%252F13530194.2021.1916154...%26oa%3DCC-BY-NC-ND...
# On older Taylor & Francis pages it is the only place the article's licence is named (beside an "Open access" badge),
# and its doubly URL-encoded "oa%3DCC-BY-NC-ND" stopped reading as a licence when the CC shorthands began to need
# token boundaries. On a Wiley issue page each listed article has its own link, and one open article licensed the
# issue. So the link is replaced by what it states: its decoded oa= value when its contentID is the page's own DOI,
# nothing otherwise (never the whole decoded link: its title= parameter is the article's title, which may name a
# licence). A page that names no DOI trusts none.
_RIGHTSLINK_OA = re.compile(r"(?<![A-Za-z])oa=[A-Za-z0-9\-+ ]+")
_RIGHTSLINK_CONTENT_ID = re.compile(r"contentID=(10\.\d{4,9}/[^&\s]+)", re.IGNORECASE)
_DOI_META_NAMES = {"citation_doi", "dc.identifier", "dc.identifier.doi", "prism.doi", "doi"}
_DOI_VALUE = re.compile(r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)?(10\.\d{4,9}/\S+)$", re.IGNORECASE)


def _page_dois(tree):
    dois = set()
    for meta in tree.iter('meta'):
        if (meta.get('name') or meta.get('property') or '').lower() in _DOI_META_NAMES:
            doi = _DOI_VALUE.match((meta.get('content') or '').strip())
            if doi:
                dois.add(doi.group(1).lower())
    return dois


def _keep_own_rightslink_licence(tree):
    """Rewrite RightsLink links so only the page's own article can state a licence; True when any link changed."""
    changed, dois = False, None
    for link in tree.xpath("//a[contains(@href, 'rightslink')]"):
        href = unquote(unquote(link.get('href')))
        oa = _RIGHTSLINK_OA.search(href)
        if not oa:
            continue
        if dois is None:  # read once, and only on a page whose links name a licence
            dois = _page_dois(tree)
        content_id = _RIGHTSLINK_CONTENT_ID.search(href)
        own = content_id and content_id.group(1).lower() in dois
        link.set('href', 'rightslink ' + oa.group(0).replace('+', ' ') if own else 'rightslink')
        changed = True
    return changed


# Text that names a licence without stating the work's (#2239, round 2), dropped from the search text:
# - a JSON schema's "enum": the list of values a field MAY take. AgEcon Search (TIND) record pages define their file
#   table's licence column with every licence on offer, and each record read as cc-by-nc-nd;
# - a map's attribution ("Map data (c) OpenStreetMap contributors CC-BY-SA", in UNT Digital Library record pages);
# - an image credit: "Image by CSTAR via Wikipedia licensed under CC-BY-SA 3.0" (a schema.org image caption),
#   "Featured image by <a ...>Katherine Lynn</a> under a CC-BY-NC-ND license" (a blog post and its description),
#   "Image by Rob Palmer via iNaturalist (CC BY-NC-SA 4.0)" (an alt text). The credit ends at the next sentence,
#   and is not one when it reaches a word for the work itself before its licence.
# A map attribution or image credit runs over text and its own <a> links only (raw or escaped, as in a script once the
# tree is serialised), so on a one-line page it cannot swallow a statement in the next element.
# - a promise to license ANOTHER version (#2239, round 3): "The author will make the Author Accepted Manuscript (AAM)
#   version available under a CC BY public copyright license." Science prints this rights-retention line on articles it
#   distributes under its own "Science Journals Default License", most of them paywalled, and each read as cc-by (12 of
#   12 stored pages). Only the promise goes ("will make ... available under"): "this accepted manuscript version is
#   made available under ..." on a repository record is a statement about the item on the page and stays.
_LICENSE_OPTIONS = re.compile(r'"enum"\s*:\s*\[[^\[\]]*\]')
_ACCEPTED_MANUSCRIPT_PROMISE = re.compile(
    r"\bwill\s+make\s+the\s+(?:author\s+)?accepted\s+manuscript(?:\s*\(AAM\))?(?:\s+version)?\s+available\s+under"
    r"(?:[^.<>\"]|</?a\b[^>]*>){0,120}", re.IGNORECASE)
# its gate: case-sensitive with a literal start, so the scan is fast ("accepted" alone is on a third of all pages)
_ACCEPTED_MANUSCRIPT_HINT = re.compile(r"ccepted\s+[Mm]anuscript")
_MAP_ATTRIBUTION = re.compile(
    r"OpenStreetMap(?:\s*(?:</a>|&lt;/a&gt;))?\s*contributors"
    r"(?:</?a\b[^>]*>|&lt;/?a\b(?:(?!&gt;)[^\n])*&gt;|[^\"<>\n]){0,200}")
# cheap gate for _IMAGE_CREDIT, which would otherwise scan every page: the usual casings only
_IMAGE_CREDIT_HINTS = ("mage by", "hoto by", "icture by", "mage credit", "hoto credit")
# (round 8: or a dash before the licence, "Photo by <name> via Flickr - CC BY-SA", a blog post's description)
_IMAGE_CREDIT = re.compile(
    r"\b(?:image|photo|picture)\s+(?:by|credit)\b"
    r"(?:(?!\b(?:article|paper|work|post|text|content)\b)(?:[^\"<>]|</?a\b[^>]*>)){0,80}?"
    r"(?:\bunder\b|\(\s*CC\b|\s[\-–—]\s*CC\b)"
    r"(?:[^\"<>.]|\.(?!\s+[A-Z])){0,120}", re.IGNORECASE)
# anchored on the newline before the comment (the caller prepends one): a fixed first character keeps the scan fast
_LICENSE_IN_CODE_COMMENT = re.compile(
    r"\n[ \t]*//[^\r\n]*(?:public\s*domain|creative\s*commons)[^\r\n]*", re.IGNORECASE)


# - a subject term named "Public Domain" (round 8): SAGE Knowledge pages list the encyclopedia's whole taxonomy in a
#   script ({'type': 'NV', 'name': ' Public Domain', 'position': '614'}), and every entry read as public-domain. Only
#   a value that is the phrase alone, under a name, label, term, keyword, subject or tag key.
_TERM_NAMED_PUBLIC_DOMAIN = re.compile(
    r"""['"](?:name|label|term|keyword|subject|tag)['"]\s*:\s*['"]\s*public\s+domain\s*['"]""", re.IGNORECASE)


def _drop_code_comments_naming_a_license(tree):
    """Drop the comment lines of code scripts that name a licence ("// Appends the Public Domain image", on every
    ROSAP and CDC Stacks record page); True when any went."""
    changed = False
    for script in tree.iter('script'):
        if 'json' in (script.get('type') or '').lower():
            continue  # data, not code
        text = script.text
        if text and '//' in text and ('ommons' in text or 'omain' in text):
            without, dropped = _LICENSE_IN_CODE_COMMENT.subn('\n', '\n' + text)
            if dropped:
                script.text = without[1:]
                changed = True
    return changed


_IMAGE_CREDIT_HINT_BYTES = tuple(h.encode("ascii") for h in _IMAGE_CREDIT_HINTS)
_PUBLIC_DOMAIN_BYTES_RE = re.compile(rb'public(?:\s|[\x80-\xff])+domain')
_WILL_MAKE_THE_BYTES_RE = re.compile(rb'will(?:\s|[\x80-\xff])+make(?:\s|[\x80-\xff])+the(?:\s|[\x80-\xff])+')
_IMG_START_BYTES_RES = (
    (b"image", re.compile(rb'image(?:\s|[\x80-\xff])+(?:by|credit)\b')),
    (b"photo", re.compile(rb'photo(?:\s|[\x80-\xff])+(?:by|credit)\b')),
    (b"picture", re.compile(rb'picture(?:\s|[\x80-\xff])+(?:by|credit)\b')),
)
_IMG_NORM_PAIRS = (
    (b"image", re.compile(rb'image[\t\n\r\x0b\x0c\x80-\xff]+(?:by|credit)'), b"imageby", b"imagecredit"),
    (b"photo", re.compile(rb'photo[\t\n\r\x0b\x0c\x80-\xff]+(?:by|credit)'), b"photoby", b"photocredit"),
    (b"picture", re.compile(rb'picture[\t\n\r\x0b\x0c\x80-\xff]+(?:by|credit)'), b"pictureby", b"picturecredit"),
)
_WILL_WS_NEXT_RE = re.compile(rb'will[\t\n\r\x0b\x0c\x80-\xff]+make')
_PUBLIC_WS_NEXT_RE = re.compile(rb'public[\t\n\r\x0b\x0c\x80-\xff]+domain')
_PD_KEY_WORDS_BYTES = frozenset((b"name", b"label", b"term", b"keyword", b"subject", b"tag"))
_WS_BYTES_SET = frozenset(b" \t\n\r\x0b\x0c")


def _drop_non_statements(text, raw_norm=None):
    """The search text without option lists, map attributions, image credits and promises about another version; the
    same object when it has none."""
    if not text:
        return text
    b_raw = encode_utf8_cached(text)
    if b_raw is None:
        if '"enum"' in text:
            text = _LICENSE_OPTIONS.sub('', text)
        if 'OpenStreetMap' in text:
            text = _MAP_ATTRIBUTION.sub('', text)
        if any(hint in text for hint in _IMAGE_CREDIT_HINTS):
            text = _IMAGE_CREDIT.sub('', text)
        if 'ccepted' in text and _ACCEPTED_MANUSCRIPT_HINT.search(text):
            text = _ACCEPTED_MANUSCRIPT_PROMISE.sub('', text)
        if 'omain' in text:
            text = _TERM_NAMED_PUBLIC_DOMAIN.sub('', text)
        return text

    if b'"enum"' in b_raw:
        new_text = _LICENSE_OPTIONS.sub('', text)
        if new_text is not text:
            text = new_text
            raw_norm = None
            b_raw = encode_utf8_cached(text)
            if b_raw is None:
                return _drop_non_statements(text)
    if b'OpenStreetMap' in b_raw:
        new_text = _MAP_ATTRIBUTION.sub('', text)
        if new_text is not text:
            text = new_text
            raw_norm = None
            b_raw = encode_utf8_cached(text)
            if b_raw is None:
                return _drop_non_statements(text)

    b_lower = None
    safe_bytes = None

    def _get_b_lower():
        nonlocal b_lower, safe_bytes
        if b_lower is None:
            safe_bytes = b_raw.isascii() or (b"\xc4\xb0" not in b_raw and b"\xc5\xbf" not in b_raw)
            if safe_bytes:
                b_lower = encode_utf8_lower_cached(text)
        return b_lower if safe_bytes else None

    if raw_norm is not None:
        might_img = False
        if b'by' in raw_norm or b'credit' in raw_norm:
            for pref, ws_re, p_by, p_cr in _IMG_NORM_PAIRS:
                if pref in raw_norm and (p_by in raw_norm or p_cr in raw_norm or ws_re.search(raw_norm) is not None):
                    might_img = True
                    break
    else:
        might_img = (
            b'mage' in b_raw or b'MAGE' in b_raw
            or b'hoto' in b_raw or b'HOTO' in b_raw
            or b'icture' in b_raw or b'ICTURE' in b_raw
        )
    if might_img:
        bl = _get_b_lower()
        if bl is None:
            text = _IMAGE_CREDIT.sub('', text)
            raw_norm = None
            b_raw = encode_utf8_cached(text)
            b_lower = None
        elif any(kw in bl and pat.search(bl) is not None for kw, pat in _IMG_START_BYTES_RES):
            new_text = _IMAGE_CREDIT.sub('', text)
            if new_text is not text:
                text = new_text
                raw_norm = None
                b_raw = encode_utf8_cached(text)
                b_lower = None

    if b_raw is not None and b'anuscript' in b_raw and b'ccepted' in b_raw and _ACCEPTED_MANUSCRIPT_HINT.search(text):
        if raw_norm is None or b'willmake' in raw_norm or (b'will' in raw_norm and b'make' in raw_norm and _WILL_WS_NEXT_RE.search(raw_norm) is not None):
            bl = _get_b_lower()
            if bl is None or (b'will' in bl and _WILL_MAKE_THE_BYTES_RE.search(bl) is not None):
                new_text = _ACCEPTED_MANUSCRIPT_PROMISE.sub('', text)
                if new_text is not text:
                    text = new_text
                    raw_norm = None
                    b_raw = encode_utf8_cached(text)
                    b_lower = None

    if b_raw is not None and b'omain' in b_raw:
        if raw_norm is None or b'publicdomain' in raw_norm or (b'public' in raw_norm and b'domain' in raw_norm and _PUBLIC_WS_NEXT_RE.search(raw_norm) is not None):
            bl = _get_b_lower()
            if bl is None:
                text = _TERM_NAMED_PUBLIC_DOMAIN.sub('', text)
            elif b'public' in bl:
                has_pd_term = False
                ws_set = _WS_BYTES_SET
                for m in _PUBLIC_DOMAIN_BYTES_RE.finditer(bl):
                    i = m.start() - 1
                    while i >= 0 and (bl[i] in ws_set or bl[i] >= 0x80):
                        i -= 1
                    if i < 0 or bl[i] not in (39, 34):  # ' or "
                        continue
                    i -= 1
                    while i >= 0 and (bl[i] in ws_set or bl[i] >= 0x80):
                        i -= 1
                    if i < 0 or bl[i] != 58:  # :
                        continue
                    i -= 1
                    while i >= 0 and (bl[i] in ws_set or bl[i] >= 0x80):
                        i -= 1
                    if i < 0 or bl[i] not in (39, 34):
                        continue
                    close_q = i
                    for klen in (3, 4, 5, 7):
                        open_q = close_q - klen - 1
                        if open_q >= 0 and bl[open_q] in (39, 34) and bl[open_q + 1:close_q] in _PD_KEY_WORDS_BYTES:
                            has_pd_term = True
                            break
                    if has_pd_term:
                        break
                if has_pd_term:
                    text = _TERM_NAMED_PUBLIC_DOMAIN.sub('', text)
    return text


def page_potential_license_text(page, keep_site_chrome=False, ojs_page=False, journal_footer=False):
    """`ojs_page`: an Open Journal Systems page, whose footer speaks for the journal (#2239, round 5; round 7 rule 1).
    `journal_footer`: on any other page, read a footer sentence that names the journal, its articles or its materials
    (round 7, rule 2)."""
    tree = get_tree(page)

    if tree is None:
        return _drop_non_statements(page)

    # the journal's own footer statements (#2239, rounds 5 and 7)
    journal_statements = [] if ojs_page or journal_footer else None
    section_removed = False if keep_site_chrome else _clear_site_chrome(tree, journal_statements, ojs=ojs_page, page=page)
    if 'rightslink' in page:
        section_removed |= _keep_own_rightslink_licence(tree)
    section_removed |= _drop_code_comments_naming_a_license(tree)

    for marker, xpath in _LICENSE_BAD_SECTIONS:
        if marker in page:
            for bad_section in xpath(tree):
                bad_section.clear()
                section_removed = True

    if section_removed:
        try:
            page = etree.tostring(tree, encoding=str)
        except Exception:
            pass
    text = _drop_non_statements(page)
    # The journal's footer statement is read only when the rest of the page names no licence: the article's own
    # statement wins, whatever its rank. Also when it is one this reader cannot read: an article's copyright block
    # that says "Licencia Creative Commons Atribución-NoComercial-CompartirIgual" over a dead link, above a footer
    # that says Attribution-ShareAlike (revistascientificas.filo.uba.ar, labelled by-nc-sa), gets no licence. Unless
    # what the rest of the page says of Creative Commons is the footer's own licence, term for term, in words
    # (round 6: revistas.ucr.ac.cr, labelled by-nc-nd from the article's block; the footer says the same).
    if journal_statements and find_normalized_license(text) is None and (
            not _speaks_of_creative_commons(tree)
            or _says_in_words(tree, find_normalized_license(journal_statements[0]))):
        text = f"{text}\n{journal_statements[0]}"
    return text


# ScienceDirect states the article's own licence in its page state, once per page:
#   "access":{"openAccess":<bool>,"openArchive":<bool>[,"license":"<url>"]}
# The same state also holds licences that are not the article's: the journal's self-archiving policy
# ("sa-user-license": the licence an author's accepted manuscript may carry after an embargo, CC BY-NC-ND on most
# journals) and open-research agreements ("or-agreement-license"). Read anywhere on the page, those turned
# paywalled articles into cc-by-nc-nd (oxjob #1794: 12 of 12 such dev pages).
_SD_ACCESS = re.compile(r'"access":\{([^{}]*"openAccess":\s*(?:true|false)[^{}]*)\}')
_SD_ACCESS_LICENSE = re.compile(r'"license":\s*"([^"]*)"')


def sciencedirect_article_license_text(page):
    """The ScienceDirect article's own licence statement: its licence URL, or '' when it states none.

    None when the page carries no ScienceDirect article state, so other pages keep the whole-page search.
    """
    if not page:
        return None
    access = _SD_ACCESS.search(page) if '"openAccess"' in page else None
    if access is None and '\\"openAccess\\"' in page:
        # some pages (peer-review reports, year-book articles) hold the state as an escaped JSON string:
        # \"access\":{\"openAccess\":false,...}; read it the same way, or the self-archiving licence leaks again
        access = _SD_ACCESS.search(page.replace('\\"', '"'))
    if access is None:
        return None
    license_url = _SD_ACCESS_LICENSE.search(access.group(1))
    return license_url.group(1) if license_url else ''


# IEEE Xplore document pages state the article's own access in the page's metadata object, on every template:
#   xplGlobal.document.metadata={..."isOpenAccess":false,...,"openAccessFlag":"F",...};
# An open-access article also names its licence in a "ccby-indicator" line ("Under a Creative Commons License", linked).
# The page template's stylesheet styles that banner on every page, open or not
# (".document-header-metrics-banner.ccby-document{padding-bottom:0}"), and the class name read as "cc by". IEEE pages
# fetched whole carry that stylesheet inline: 147,579 of the 148,479 parsed in the week of 2 Nov 2026 read cc-by,
# ~160K paywalled works served as hybrid open access (oxjob #2417). A stylesheet never states a licence.
_IEEE_METADATA = 'xplGlobal.document.metadata='
_IEEE_IS_OPEN_ACCESS = re.compile(r'"isOpenAccess":\s*(true|false)')
_STYLE_BLOCK = re.compile(r'<style\b[^>]*>.*?</style\s*>', re.IGNORECASE | re.DOTALL)


def ieee_article_page(page):
    """True / False: the IEEE Xplore article's metadata says it is / is not open access. None when the page carries
    no IEEE Xplore document metadata, so other pages keep the whole-page search."""
    if not page:
        return None
    start = page.find(_IEEE_METADATA)
    if start == -1:
        return None
    end = page.find('</script>', start)
    flag = _IEEE_IS_OPEN_ACCESS.search(page, start, end if end != -1 else len(page))
    return None if flag is None else flag.group(1) == 'true'


def license_search_text(page, resolved_url=None, ojs_page=False, journal_footer=False):
    """The text the licence regexes run over, on both the publisher and the repository path.

    A ScienceDirect page counts only its article's own licence statement (repository records such as Zenodo
    deposits often resolve to the ScienceDirect page, so the repository path needs the same rule), an IEEE Xplore
    page none when its metadata says the article is not open access (else the page without its stylesheets), a Taylor & Francis
    book page its product's, an ACL Anthology page the footer sentence for the paper's year, a Common Ground
    (cgscholar.com) article page its article's licenseType, a UNSWorks item page its own dc.rights values; any other
    page is searched whole, minus site chrome (kept on hosts whose footer licenses every article). `ojs_page`: the page is an
    Open Journal Systems page (is_ojs_page), whose footer may state the journal's own licence. `journal_footer`: any
    other page's footer may too, in a sentence that names the journal, its articles or its materials (round 7).
    """
    sd_license_text = sciencedirect_article_license_text(page)
    if sd_license_text is not None:
        return sd_license_text
    page = drop_dspace_cris_licence_vocabulary(page)
    page = drop_weko3_search_form(page)
    ieee_open = ieee_article_page(page)
    if ieee_open is False:
        return ''
    if ieee_open:
        page = _STYLE_BLOCK.sub('', page)
    tf_license_text = taylorfrancis_product_license_text(page)
    if tf_license_text is not None:
        return tf_license_text
    acl_license_text = acl_anthology_license_text(page, resolved_url)
    if acl_license_text is not None:
        return acl_license_text
    escholarship_text = escholarship_item_license_text(page, resolved_url)
    if escholarship_text is not None:
        return escholarship_text
    cgscholar_text = cgscholar_article_license_text(page, resolved_url)
    if cgscholar_text is not None:
        return cgscholar_text
    unsworks_license_text = unsworks_item_license_text(page, resolved_url)
    if unsworks_license_text is not None:
        return unsworks_license_text
    return page_potential_license_text(page, keep_site_chrome=site_license_covers_articles(resolved_url),
                                       ojs_page=ojs_page, journal_footer=journal_footer)


def _itertext_soup(element, skip_ids=None):
    """Yield text strings matching lxml `element.itertext()` (skipping Comments/PI/Decl/Doctype)."""
    if skip_ids is None and "_ch" not in element.__dict__:
        c_el = element.__dict__.get("_c_el")
        if c_el is not None:
            return list(c_el.itertext())
    from bs4.element import Tag, NavigableString, Comment, ProcessingInstruction, Declaration, Doctype
    _Tag = Tag
    _NavStr = NavigableString
    _str = str
    _NON_TEXT = (Comment, ProcessingInstruction, Declaration, Doctype)
    out = []
    append = out.append

    def _walk(node):
        ch = node._ch
        if ch is None:
            ch = node.contents
        for c in ch:
            tc = type(c)
            if tc is _str or tc is _NavStr:
                if c:
                    append(c)
            elif tc is _Tag:
                if skip_ids is not None and id(c) in skip_ids:
                    continue
                sub = c._ch
                if sub is None:
                    sub = c.contents
                if sub:
                    _walk(c)
            elif isinstance(c, _NavStr) and not isinstance(c, _NON_TEXT):
                if c:
                    append(c)

    _walk(element)
    return out


def _licenses_named_soup(element):
    """Soup-native equivalent of `_licenses_named(element)`."""
    c_el = element.__dict__.get("_c_el") if "_ch" not in element.__dict__ else None
    if c_el is not None:
        texts = list(c_el.itertext())
        hrefs = []
        img_srcs = []
        for el in c_el.iter():
            tg = el.tag
            if tg == 'a':
                hrefs.append(el.get('href') or '')
            elif tg == 'img':
                src = el.get('src')
                if src:
                    img_srcs.append(src)
    else:
        from bs4.element import Tag, NavigableString, Comment, ProcessingInstruction, Declaration, Doctype
        _Tag = Tag
        _NavStr = NavigableString
        _str = str
        _NON_TEXT = (Comment, ProcessingInstruction, Declaration, Doctype)
        texts = []
        hrefs = []
        img_srcs = []

        def _walk(node):
            if node.name == 'a':
                hrefs.append(node.attrs.get('href') or '')
            elif node.name == 'img':
                src = node.attrs.get('src')
                if src:
                    img_srcs.append(src)
            ch = node._ch
            if ch is None:
                ch = node.contents
            for c in ch:
                tc = type(c)
                if tc is _str or tc is _NavStr:
                    if c:
                        texts.append(c)
                elif tc is _Tag:
                    _walk(c)
                elif isinstance(c, _NavStr) and not isinstance(c, _NON_TEXT):
                    if c:
                        texts.append(c)

        _walk(element)
    named = " ".join([" ".join(texts)] + hrefs)
    named_l = named.lower()
    if 'cc' in named_l or 'ommons' in named_l:
        licenses = {find_normalized_license(mention.group(0)) for mention in _EXACT_LICENSE_MENTION.finditer(named)}
    else:
        licenses = set()
    for src in img_srcs:
        if '/l/' in src or '/L/' in src:
            if badge := _LICENSE_BADGE.search(src):
                licenses.add(find_normalized_license("cc-" + badge.group(1)))
    return licenses - {None}


def _article_statements_soup(section):
    """Soup-native equivalent of `_article_statements(section)`."""
    text = " ".join(_itertext_soup(section))
    if 'rticle' not in text and 'RTICLE' not in text:
        return []
    text = re.sub(r"\s+", " ", text)
    return [m.group(0) for m in _ARTICLE_STATEMENT.finditer(text)
            if find_normalized_license(m.group(0))
            and not _CONDITION_BEFORE.search(text, max(0, m.start() - 12), m.start())]


def _flow_text_soup(element, cleared_ids=None, kept_by_id=None):
    """Soup-native equivalent of `_flow_text(element)`."""
    from bs4.element import Tag, NavigableString, Comment, ProcessingInstruction, Declaration, Doctype
    _Tag = Tag
    _NavStr = NavigableString
    _NON_TEXT = (Comment, ProcessingInstruction, Declaration, Doctype)
    _str = str
    parts = []
    append = parts.append

    def walk(node):
        skip_tail = False
        ch = node._ch
        if ch is None:
            ch = node.contents
        for c in ch:
            tc = type(c)
            if tc is _str or tc is _NavStr:
                if not skip_tail:
                    append(c)
            elif tc is _Tag:
                skip_tail = False
                cname = c.name
                if cleared_ids is not None and id(c) in cleared_ids:
                    skip_tail = True
                    if cname in _FLOW_TAGS:
                        if kept_by_id and id(c) in kept_by_id:
                            append(' . ')
                    else:
                        append(' . ')
                    continue
                if cname in _FLOW_TAGS:
                    href = c.attrs.get('href') if cname == 'a' else None
                    href = f" {href.strip()} " if href and 'creativecommons.org/licenses/' in href else ''
                    append(href or (' ' if cname == 'br' else ''))
                    walk(c)
                    append(href)
                else:
                    append(' . ')
            elif isinstance(c, _NON_TEXT):
                skip_tail = False
            elif isinstance(c, _NavStr):
                if not skip_tail:
                    append(c)

    walk(element)
    return "".join(parts)


def _with_block_licence_soup(statement, element, block):
    if find_normalized_license(statement) or not _CREATIVE_COMMONS.search(statement):
        return statement
    if not block:
        block.append(_licenses_named_soup(element))
    if len(block[0]) != 1:
        return statement
    license = next(iter(block[0]))
    if 'cc-' + "".join(term for term, words in _TERMS_IN_WORDS if words.search(statement)) != license:
        return statement
    return f"{statement} https://creativecommons.org/licenses/{license[3:]}/"


def _journal_names_soup(soup, idx, cleared_ids, ojs=True):
    """Soup-native equivalent of `_journal_names(tree, ojs=True)`."""
    from bs4.element import NavigableString
    patterns, titles = set(), []

    def _is_cleared(node):
        if not cleared_ids:
            return False
        p = node
        while p is not None and p is not soup:
            if id(p) in cleared_ids:
                return True
            p = p.parent
        return False

    def add(name):
        words = re.findall(r"\w+", _fold(name))
        if len("".join(words)) >= 3 and name.strip().lower() not in _NO_NAME:
            patterns.add(r"(?<!\w)" + r"[\W_]+".join(map(re.escape, words)) + r"(?!\w)")

    def add_title(title):
        add(title)
        add(re.split(r":|\s\(|\s[-–—]\s", title, maxsplit=1)[0])

    def add_address(url):
        address = re.sub(r"^https?://(?:www\.)?|/(?:index)?/?$", "", url, flags=re.IGNORECASE)
        if '/' in address:
            patterns.add(re.escape(address))
            add(address.rsplit('/', 1)[1])

    for meta in idx.by_tag.get('meta', ()):
        if _is_cleared(meta):
            continue
        attrs = meta.attrs
        name = (attrs.get('name') or '').lower()
        content = (attrs.get('content') or '').strip()
        if name == 'generator' and _OTHER_PKP_SOFTWARE.match(content):
            return False
        if name not in _JOURNAL_NAME_TAGS:
            continue
        if re.match(r"https?://", content, re.IGNORECASE):
            if ojs:
                add_address(content)
        else:
            add_title(content)
            titles.append(content)
    if not ojs:
        if patterns and not any(re.search(r"[A-Za-z]", title) for title in titles):
            patterns.add(_LATIN_TITLE_LICENSED)
        return re.compile("|".join(sorted(patterns)), re.IGNORECASE) if patterns else None
    title = ''
    for t in idx.by_tag.get('title', ()):
        if not _is_cleared(t):
            tch = t._ch
            if tch is None:
                tch = t.contents
            if tch and (type(tch[0]) is str or type(tch[0]) is NavigableString):
                title = str(tch[0])
            break
    if '|' in title:
        add(title.rsplit('|', 1)[1])
    for link in idx.by_tag.get('link', ()):
        if _is_cleared(link):
            continue
        attrs = link.attrs
        feed = _OJS_FEED.match((attrs.get('href') or '').strip())
        if feed and feed.group(1).rsplit('/', 1)[1].lower() not in _NO_NAME:
            add_address(feed.group(1))
            add_title(_FEED_KIND.sub('', attrs.get('title') or ''))
    return re.compile("|".join(sorted(patterns)), re.IGNORECASE) if patterns else None


def _next_lxml_element_sibling(el):
    """Equivalent to lxml `el.getnext()` when caller checks `isinstance(following.tag, str)`."""
    from bs4.element import Tag, NavigableString, Comment, ProcessingInstruction, Declaration, Doctype
    _Tag = Tag
    _NON_TEXT = (Comment, ProcessingInstruction, Declaration, Doctype)
    s = el.next_sibling
    while s is not None:
        ts = type(s)
        if ts is _Tag:
            return s
        if isinstance(s, _NON_TEXT):
            return None  # Comment/PI/etc. is a node in lxml with non-str tag
        s = s.next_sibling
    return None


def _journal_statements_soup(section, names, ojs=True):
    """Soup-native equivalent of `_journal_statements(section, names, ojs=True)`."""
    from bs4.element import Tag
    _Tag = Tag

    # Fast check: license hint in text or cc link href
    has_cc_link = False
    tag_list = []

    def _collect_tags(node):
        nonlocal has_cc_link
        tag_list.append(node)
        if not has_cc_link and node.name == 'a':
            href = node.attrs.get('href')
            if href and 'creativecommons.org/licenses/' in href:
                has_cc_link = True
        nch = node._ch
        if nch is None:
            nch = node.contents
        for c in nch:
            if type(c) is _Tag:
                _collect_tags(c)

    _collect_tags(section)
    if not has_cc_link and not _LICENSE_HINT.search(" ".join(_itertext_soup(section))):
        return []
    if callable(names):
        names = names()
    if names is False:
        return []
    statements = []
    for element in tag_list:
        ename = element.name
        if (ename in _FLOW_TAGS and element is not section) or ename in ('script', 'style'):
            continue
        text = _flow_text_soup(element)
        following = _next_lxml_element_sibling(element)
        if following is not None and following.name not in _FLOW_TAGS and _ENDS_UNDER.search(text):
            text = f"{text} {_flow_text_soup(following)}"
        if not _LICENSE_HINT.search(text):
            continue
        text = re.sub(r"\s+", " ", text)
        found = len(statements)
        subjects = [(subject, False) for subject in (_OJS_SUBJECT if ojs else _JOURNAL_SUBJECT).finditer(text)] + [
            (subject, True) for subject in (names.finditer(_fold(text)) if names else ())]
        if not ojs and not names and 'under' in text:
            subjects += [(subject, True) for subject in _JOURNAL_TITLE_LICENSED.finditer(text)
                         if _JOURNAL_WORD.search(subject.group(0))]
        block = []
        for subject, is_name in subjects:
            statement = text[subject.start():subject.end()] + _SENTENCE_FROM.match(text, subject.end()).group(0)
            statement = _with_block_licence_soup(statement, element, block)
            subject_end = subject.end() - subject.start()
            license_start = _LICENSE_START.search(statement, subject_end)
            if not license_start or not (find_normalized_license(statement) or '').startswith('cc-by'):
                continue
            between = re.sub(r"https?://\S*", " ", statement[subject_end:license_start.start()])
            if license_start.start() - subject_end > (120 if is_name else 200) or (
                    is_name and not _LICENSING_WORD.search(between) and (_OTHER_WORD.search(between) or not ojs)):
                continue
            if not ojs and not _LICENSE_START.search(_ADDRESS.sub(" ", statement), subject_end):
                continue
            if _NOT_THE_JOURNAL.search(statement, 0 if is_name else subject_end, license_start.start()) \
                    or _ONLY_SOME_ARTICLES.search(statement) \
                    or _CONDITION_BEFORE.search(text, max(0, subject.start() - 12), subject.start()) \
                    or _OF_THE_SUBJECT.search(text, max(0, subject.start() - 30), subject.start()):
                continue
            statements.append(statement)
        if ojs and len(statements) == found:
            statements.extend(_licence_lines(text))
    return statements


def _speaks_of_creative_commons_soup(soup, cleared_ids, kept_by_id):
    """Soup-native equivalent of `_speaks_of_creative_commons(tree)`."""
    from bs4.element import Tag, NavigableString, Comment, ProcessingInstruction, Declaration, Doctype
    _Tag = Tag
    _NavStr = NavigableString
    _NON_TEXT = (Comment, ProcessingInstruction, Declaration, Doctype)
    _str = str
    visible = []
    append = visible.append

    def _walk(node):
        skip_tail = False
        nch = node._ch
        if nch is None:
            nch = node.contents
        for c in nch:
            tc = type(c)
            if tc is _str or tc is _NavStr:
                if not skip_tail and c:
                    append(c)
            elif tc is _Tag:
                skip_tail = False
                cid = id(c)
                if cid in cleared_ids:
                    skip_tail = True
                    if kept_by_id and cid in kept_by_id:
                        visible.extend(kept_by_id[cid])
                    continue
                if c.name in ('script', 'style'):
                    continue
                cch = c._ch
                if cch is None:
                    cch = c.contents
                if cch:
                    _walk(c)
            elif isinstance(c, _NON_TEXT):
                skip_tail = False
            elif isinstance(c, _NavStr):
                if not skip_tail and c:
                    append(c)

    _walk(soup)
    return _CREATIVE_COMMONS.search(" ".join(visible)) is not None


def _says_in_words_soup(soup, cleared_ids, kept_by_id, license):
    """Soup-native equivalent of `_says_in_words(tree, license)`."""
    from bs4.element import Tag
    _Tag = Tag

    def _check_text(text):
        if not _CREATIVE_COMMONS.search(text):
            return True
        text = re.sub(r"\s+", " ", text)
        for mention in _CREATIVE_COMMONS.finditer(text):
            end = text.find('. ', mention.end())
            sentence = text[text.rfind('. ', 0, mention.start()) + 1:len(text) if end < 0 else end]
            terms = [term for term, words in _TERMS_IN_WORDS if words.search(sentence)]
            if 'cc-' + "".join(terms) != license:
                return False
        return True

    def _walk(node):
        nch = node._ch
        if nch is None:
            nch = node.contents
        for c in nch:
            if type(c) is not _Tag:
                continue
            cid = id(c)
            if cid in cleared_ids:
                if kept_by_id and cid in kept_by_id:
                    for st in kept_by_id[cid]:
                        if not _check_text(st):
                            return False
                continue
            cname = c.name
            if cname not in _FLOW_TAGS and cname not in ('script', 'style'):
                if not _check_text(_flow_text_soup(c, cleared_ids, kept_by_id)):
                    return False
            cch = c._ch
            if cch is None:
                cch = c.contents
            if cch and not _walk(c):
                return False
        return True

    return _walk(soup)


def _clear_all_but_main_soup(element, mains, holders, cleared_ids, cleared_els):
    from bs4.element import Tag
    _Tag = Tag
    cleared = False
    ech = element._ch
    if ech is None:
        ech = element.contents
    for child in ech:
        if type(child) is not _Tag:
            continue
        cid = id(child)
        if cid in mains:
            continue
        if cid in holders:
            cleared |= _clear_all_but_main_soup(child, mains, holders, cleared_ids, cleared_els)
        else:
            cleared_ids.add(cid)
            cleared_els.append(child)
            cleared = True
    return cleared


def _clear_site_chrome_soup(soup, idx, journal_statements=None, ojs=True):
    """Soup-native non-mutating equivalent of `_clear_site_chrome(tree, ...)`."""
    mains = set()
    main_tags = []
    for t in idx.by_tag.get('main', ()):
        tid = id(t)
        if tid not in mains:
            mains.add(tid)
            main_tags.append(t)
    for t in idx.by_attr_val.get(('role', 'main'), ()):
        if t.name not in ('nav', 'footer'):
            tid = id(t)
            if tid not in mains:
                mains.add(tid)
                main_tags.append(t)
    holders = set()
    for m in main_tags:
        p = m.parent
        while p is not None and p is not soup:
            holders.add(id(p))
            p = p.parent

    cleared_ids = set()
    cleared_els = []
    kept_by_id = {}
    cleared = False
    known = []

    def names():
        if not known:
            known.append(_journal_names_soup(soup, idx, cleared_ids, ojs))
        return known[0]

    named = set()

    # Build the 4 chrome candidate groups in exact _SITE_CHROME_XPATHS order
    footer_class_id_cands = []
    seen_fc = set()
    if idx.by_class and 'footer' in idx.class_names_str:
        by_class = idx.by_class
        for cls in by_class:
            if 'footer' in cls and (cls == 'footer' or 'footer-' in cls or '-footer' in cls or '_footer' in cls):
                for t in by_class[cls]:
                    tid = id(t)
                    if tid not in seen_fc:
                        seen_fc.add(tid)
                        footer_class_id_cands.append(t)
    if idx.by_id and 'footer' in idx.id_names_str:
        by_id = idx.by_id
        for idv in by_id:
            if 'footer' in idv and (idv.startswith('footer') or '-footer' in idv or '_footer' in idv):
                for t in by_id[idv]:
                    tid = id(t)
                    if tid not in seen_fc:
                        seen_fc.add(tid)
                        footer_class_id_cands.append(t)
    if len(footer_class_id_cands) > 1:
        tag_pos = idx.tag_pos
        footer_class_id_cands.sort(key=lambda t: tag_pos[id(t)])

    groups = (
        idx.by_tag.get('footer', ()),
        idx.by_tag.get('nav', ()),
        idx.by_attr_val.get(('role', 'contentinfo'), ()),
        footer_class_id_cands,
    )

    for group in groups:
        for section in group:
            sid = id(section)
            if sid in cleared_ids or sid in mains or section.name in ('html', 'body'):
                continue
            attrs = section.attrs
            id_val = attrs.get('id')
            id_str = id_val if type(id_val) is str else (' '.join(id_val) if isinstance(id_val, list) else (str(id_val) if id_val is not None else ''))
            cls_val = attrs.get('class')
            cls_str = ' '.join(cls_val) if isinstance(cls_val, list) else (cls_val or '')
            if (id_str or cls_str) and _NOT_FOOTER.search(f"{id_str} {cls_str}"):
                continue
            if cls_str and _ARTICLE_OWN_FOOTER.search(cls_str):
                has_article_anc = False
                p = section.parent
                while p is not None and p is not soup:
                    if p.name == 'article':
                        has_article_anc = True
                        break
                    p = p.parent
                if has_article_anc:
                    continue
            if sid not in holders:
                # Check if already cleared via an enclosing element
                already_gone = False
                p = section.parent
                while p is not None and p is not soup:
                    if id(p) in cleared_ids:
                        already_gone = True
                        break
                    p = p.parent
                if already_gone:
                    continue
                statements = []
                # Single-pass walk of `section` for article statements, journal statements gate, and named licences
                s_hrefs = []
                s_img_srcs = []
                s_has_cc_link = False
                sh_app = s_hrefs.append
                si_app = s_img_srcs.append
                c_sec = section.__dict__.get("_c_el") if "_ch" not in section.__dict__ else None
                if c_sec is not None:
                    s_texts = list(c_sec.itertext())
                    for el in c_sec.iter():
                        tg = el.tag
                        if tg == 'a':
                            href = el.get('href') or ''
                            sh_app(href)
                            if not s_has_cc_link and 'creativecommons.org/licenses/' in href:
                                s_has_cc_link = True
                        elif tg == 'img':
                            src = el.get('src')
                            if src and ('/l/' in src or '/L/' in src):
                                si_app(src)
                else:
                    from bs4.element import Tag as _BsTag, NavigableString as _BsNavStr, Comment as _BsCmt, ProcessingInstruction as _BsPI, Declaration as _BsDecl, Doctype as _BsDT
                    _NON_TXT = (_BsCmt, _BsPI, _BsDecl, _BsDT)
                    s_texts = []
                    st_app = s_texts.append

                    def _walk_sec(node):
                        nonlocal s_has_cc_link
                        nname = node.name
                        if nname == 'a':
                            href = node.attrs.get('href') or ''
                            sh_app(href)
                            if not s_has_cc_link and 'creativecommons.org/licenses/' in href:
                                s_has_cc_link = True
                        elif nname == 'img':
                            src = node.attrs.get('src')
                            if src and ('/l/' in src or '/L/' in src):
                                si_app(src)
                        nch = node._ch
                        if nch is None:
                            nch = node.contents
                        for c in nch:
                            tc = type(c)
                            if tc is str or tc is _BsNavStr:
                                if c:
                                    st_app(c)
                            elif tc is _BsTag:
                                _walk_sec(c)
                            elif isinstance(c, _BsNavStr) and not isinstance(c, _NON_TXT):
                                if c:
                                    st_app(c)

                    _walk_sec(section)
                sec_text = " ".join(s_texts)
                if 'rticle' in sec_text or 'RTICLE' in sec_text:
                    sec_norm = re.sub(r"\s+", " ", sec_text)
                    statements = [
                        m.group(0) for m in _ARTICLE_STATEMENT.finditer(sec_norm)
                        if find_normalized_license(m.group(0))
                        and not _CONDITION_BEFORE.search(sec_norm, max(0, m.start() - 12), m.start())
                    ]
                if journal_statements is not None and (s_has_cc_link or _LICENSE_HINT.search(sec_text)):
                    journal_statements.extend(_journal_statements_soup(section, names, ojs))
                # _licenses_named from already-collected texts, hrefs, and img srcs
                sec_named = " ".join([sec_text] + s_hrefs) if s_hrefs else sec_text
                sec_named_l = sec_named.lower()
                if 'cc' in sec_named_l or 'ommons' in sec_named_l:
                    for mention in _EXACT_LICENSE_MENTION.finditer(sec_named):
                        lic_m = find_normalized_license(mention.group(0))
                        if lic_m is not None:
                            named.add(lic_m)
                for src in s_img_srcs:
                    if badge := _LICENSE_BADGE.search(src):
                        lic_b = find_normalized_license("cc-" + badge.group(1))
                        if lic_b is not None:
                            named.add(lic_b)
                cleared_ids.add(sid)
                cleared_els.append(section)
                if statements:
                    kept_by_id[sid] = statements
                cleared = True
            elif section.name in ('nav', 'footer') or attrs.get('role') == 'contentinfo':
                cleared |= _clear_all_but_main_soup(section, mains, holders, cleared_ids, cleared_els)

    if len(named) > 1:
        kept_by_id.clear()
    if journal_statements and len(named | set(map(find_normalized_license, journal_statements))) != 1:
        del journal_statements[:]
    return cleared, cleared_ids, kept_by_id, cleared_els


def _cleared_elements_have_hint(cleared_els, cleared_ids, soup):
    from bs4.element import Tag
    from parseland_lib.fast_soup import _fast_decode_html_filtered
    _Tag = Tag
    _str = str
    # Filter out elements whose ancestor is also cleared so we never serialize subtrees twice.
    if len(cleared_els) > 1:
        top_els = [el for el in cleared_els if not _is_under_cleared(el.parent, cleared_ids, soup)]
    else:
        top_els = cleared_els
    if not top_els:
        return False
    s = _fast_decode_html_filtered(None, (), nodes=top_els)
    if s is None or page_might_have_license_or_hybrid(s, check_hybrid=True):
        return True
    # Check tail text (immediate following sibling string nodes cleared by lxml clear()) in O(|parent._ch|)
    seen_parents = set()
    tail_parts = []
    for el in top_els:
        c_el = el.__dict__.get("_c_el")
        if c_el is not None and "_ch" not in el.__dict__:
            tl = c_el.tail
            if tl and len(tl) >= 4:
                tail_parts.append(tl)
            continue
        parent = el.parent
        if parent is None:
            continue
        pid = id(parent)
        if pid in seen_parents:
            continue
        seen_parents.add(pid)
        pch = parent._ch
        if pch is None:
            pch = parent.contents
        after_cleared = False
        for node in pch:
            if type(node) is _Tag:
                after_cleared = id(node) in cleared_ids
            elif after_cleared and isinstance(node, _str) and len(node) >= 4:
                tail_parts.append(node)
    if tail_parts and page_might_have_license_or_hybrid("\n".join(tail_parts), check_hybrid=True):
        return True
    return False


def _is_under_cleared(node, cleared_ids, soup):
    if not cleared_ids:
        return False
    p = node
    while p is not None and p is not soup:
        if id(p) in cleared_ids:
            return True
        p = p.parent
    return False


def _script_text_soup(script):
    if "_ch" not in script.__dict__:
        c_el = script.__dict__.get("_c_el")
        if c_el is not None:
            return c_el.text or ''
    from bs4.element import NavigableString
    contents = script._ch
    if contents is None:
        contents = script.contents
    if not contents:
        return ''
    c0 = contents[0]
    if len(contents) == 1 and (type(c0) is str or type(c0) is NavigableString):
        return str(c0)
    for c in contents:
        if type(c) is str or isinstance(c, NavigableString):
            return str(c)
    return ''


def _has_raw_entity_split_hint(rn):
    if b"&" not in rn:
        return False
    return (
        b"creativecommons.org&#" in rn
        or b"which&nbsp;permits" in rn
        or b"&nbsp;commons" in rn
        or b"&nbsp;domain" in rn
        or b"licenses&#" in rn
        or b"creative&" in rn
        or b"&nbsp;by" in rn
        or b"public&" in rn
        or b"cc&" in rn
    )


def _is_under_cleared_c(el, cleared_cels):
    if not cleared_cels:
        return False
    p = el
    while p is not None:
        if p in cleared_cels:
            return True
        p = p.getparent()
    return False


def _itertext_c(el, cleared_cels):
    if not cleared_cels:
        return "".join(el.itertext())
    parts = []
    append = parts.append
    _str = str

    def _walk(node):
        if node in cleared_cels:
            return
        t = node.text
        if t:
            append(t)
        for ch in node:
            if type(ch.tag) is _str:
                if ch not in cleared_cels:
                    _walk(ch)
                    tl = ch.tail
                    if tl:
                        append(tl)
            else:
                tl = ch.tail
                if tl:
                    append(tl)

    _walk(el)
    return "".join(parts)


def _clear_all_but_main_c(element, mains, holders, cleared_cels, cleared_list):
    _str = str
    cleared = False
    for child in element:
        if type(child.tag) is not _str:
            continue
        if child in mains:
            continue
        if child in holders:
            cleared |= _clear_all_but_main_c(child, mains, holders, cleared_cels, cleared_list)
        else:
            cleared_cels.add(child)
            cleared_list.append(child)
            cleared = True
    return cleared


def _clear_site_chrome_c(soup, idx, journal_statements=None, ojs=True):
    """Pure-C non-mutating equivalent of `_clear_site_chrome(tree, ...)` on `_CSoupIndex`."""
    from parseland_lib.c_soup import _c_doc_key
    c_by_tag = idx._c_by_tag
    c_by_class = idx._c_by_class
    c_by_id = idx._c_by_id
    role_map = idx._get_c_by_attr_val('role')

    mains = set()
    main_cels = []
    for el in c_by_tag.get('main', ()):
        if el not in mains:
            mains.add(el)
            main_cels.append(el)
    if role_map:
        for el in role_map.get('main', ()):
            if el.tag not in ('nav', 'footer') and el not in mains:
                mains.add(el)
                main_cels.append(el)
    holders = set()
    for m in main_cels:
        p = m.getparent()
        while p is not None:
            holders.add(p)
            p = p.getparent()

    cleared_cels = set()
    cleared_list = []
    kept_cels = {}
    cleared = False
    known = []

    def names():
        if not known:
            wrap = soup._wrap_c
            c_ids = {id(wrap(el)) for el in cleared_cels}
            known.append(_journal_names_soup(soup, idx, c_ids, ojs))
        return known[0]

    named = set()
    cleared_sections = []

    footer_class_id_cands = []
    seen_fc = set()
    if c_by_class and 'footer' in idx.class_names_str:
        for cls, els in c_by_class.items():
            if 'footer' in cls and (cls == 'footer' or 'footer-' in cls or '-footer' in cls or '_footer' in cls):
                for el in els:
                    if el not in seen_fc:
                        seen_fc.add(el)
                        footer_class_id_cands.append(el)
    if c_by_id and 'footer' in idx.id_names_str:
        for idv, els in c_by_id.items():
            if 'footer' in idv and (idv.startswith('footer') or '-footer' in idv or '_footer' in idv):
                for el in els:
                    if el not in seen_fc:
                        seen_fc.add(el)
                        footer_class_id_cands.append(el)
    if len(footer_class_id_cands) > 1:
        footer_class_id_cands.sort(key=_c_doc_key)

    groups = (
        c_by_tag.get('footer', ()),
        c_by_tag.get('nav', ()),
        role_map.get('contentinfo', ()) if role_map else (),
        footer_class_id_cands,
    )

    for group in groups:
        for c_sec in group:
            tg = c_sec.tag
            if c_sec in cleared_cels or c_sec in mains or tg == 'html' or tg == 'body':
                continue
            id_str = c_sec.get('id') or ''
            cls_str = c_sec.get('class') or ''
            if (id_str or cls_str) and _NOT_FOOTER.search(f"{id_str} {cls_str}"):
                continue
            if cls_str and _ARTICLE_OWN_FOOTER.search(cls_str):
                has_article_anc = False
                p = c_sec.getparent()
                while p is not None:
                    if p.tag == 'article':
                        has_article_anc = True
                        break
                    p = p.getparent()
                if has_article_anc:
                    continue
            if c_sec not in holders:
                already_gone = False
                p = c_sec.getparent()
                while p is not None:
                    if p in cleared_cels:
                        already_gone = True
                        break
                    p = p.getparent()
                if already_gone:
                    continue
                statements = []
                if journal_statements is not None:
                    s_texts = list(c_sec.itertext())
                    sec_text = " ".join(s_texts)
                    if 'rticle' in sec_text or 'RTICLE' in sec_text:
                        sec_norm = re.sub(r"\s+", " ", sec_text)
                        statements = [
                            m.group(0) for m in _ARTICLE_STATEMENT.finditer(sec_norm)
                            if find_normalized_license(m.group(0))
                            and not _CONDITION_BEFORE.search(sec_norm, max(0, m.start() - 12), m.start())
                        ]
                    s_has_cc_link = False
                    for el in c_sec.iter('a'):
                        href = el.get('href')
                        if href and 'creativecommons.org/licenses/' in href:
                            s_has_cc_link = True
                            break
                    if s_has_cc_link or _LICENSE_HINT.search(sec_text):
                        journal_statements.extend(_journal_statements_soup(soup._wrap_c(c_sec), names, ojs))
                else:
                    # Fast zero-join guard: `_ARTICLE_STATEMENT` requires both "article" and "under";
                    # neither contains a space so both must appear inside individual text chunks.
                    has_art = False
                    has_under = False
                    for t in c_sec.itertext():
                        if not has_art and ('rticle' in t or 'RTICLE' in t):
                            has_art = True
                            if has_under:
                                break
                        if not has_under and ('nder' in t or 'NDER' in t):
                            has_under = True
                            if has_art:
                                break
                    if has_art and has_under:
                        sec_norm = " ".join(" ".join(c_sec.itertext()).split())
                        statements = [
                            m.group(0) for m in _ARTICLE_STATEMENT.finditer(sec_norm)
                            if find_normalized_license(m.group(0))
                            and not _CONDITION_BEFORE.search(sec_norm, max(0, m.start() - 12), m.start())
                        ]
                cleared_cels.add(c_sec)
                cleared_list.append(c_sec)
                cleared_sections.append(c_sec)
                if statements:
                    kept_cels[c_sec] = statements
                cleared = True
            elif tg == 'nav' or tg == 'footer' or c_sec.get('role') == 'contentinfo':
                cleared |= _clear_all_but_main_c(c_sec, mains, holders, cleared_cels, cleared_list)

    if kept_cels or journal_statements:
        for c_sec in cleared_sections:
            s_hrefs = []
            s_img_srcs = []
            sh_app = s_hrefs.append
            si_app = s_img_srcs.append
            for el in c_sec.iter('a', 'img'):
                if el.tag == 'a':
                    sh_app(el.get('href') or '')
                else:
                    src = el.get('src')
                    if src and ('/l/' in src or '/L/' in src):
                        si_app(src)
            sec_text = " ".join(c_sec.itertext())
            sec_named = " ".join([sec_text] + s_hrefs) if s_hrefs else sec_text
            sec_named_l = sec_named.lower()
            if 'cc' in sec_named_l or 'ommons' in sec_named_l:
                for mention in _EXACT_LICENSE_MENTION.finditer(sec_named):
                    lic_m = find_normalized_license(mention.group(0))
                    if lic_m is not None:
                        named.add(lic_m)
            for src in s_img_srcs:
                if badge := _LICENSE_BADGE.search(src):
                    lic_b = find_normalized_license("cc-" + badge.group(1))
                    if lic_b is not None:
                        named.add(lic_b)
        if len(named) > 1:
            kept_cels.clear()
        if journal_statements and len(named | set(map(find_normalized_license, journal_statements))) != 1:
            del journal_statements[:]
    return cleared, cleared_cels, kept_cels, cleared_list


def _cleared_cels_have_hint(cleared_list, cleared_cels, soup):
    if len(cleared_list) > 1:
        top_cels = [el for el in cleared_list if not _is_under_cleared_c(el.getparent(), cleared_cels)]
    else:
        top_cels = cleared_list
    if not top_cels:
        return False
    b_cleared = b"".join(
        etree.tostring(cel, method="html", encoding="utf-8", with_tail=True)
        for cel in top_cels
    )
    if not b_cleared:
        return False
    if not b_cleared.isascii() and (b"\xc4\xb0" in b_cleared or b"\xe2\x84\xaa" in b_cleared):
        return True
    return _bytes_might_have_license_or_hybrid(
        b_cleared.translate(_TRANS_LOWER, b" -"), check_hybrid=True
    )


def _page_potential_license_text_c(
    soup,
    idx,
    keep_site_chrome=False,
    ojs_page=False,
    journal_footer=False,
    drop_style=False,
    dspace_cris=False,
    dspace_angular=False,
    _rb=None,
):
    """Pure-C implementation of `page_potential_license_text_from_soup` for `_CSoupIndex`."""
    from parseland_lib.fast_soup import _fast_decode_c_filtered_cels
    c_by_tag = idx._c_by_tag
    if not c_by_tag:
        return _drop_non_statements(str(soup), raw_norm=soup._raw_norm)

    rb = _rb if _rb is not None else (soup.raw_bytes_if_safe() if soup._str_cache is None else None)
    str_cache = soup._str_cache

    journal_statements = [] if ojs_page or journal_footer else None
    if keep_site_chrome:
        section_removed, cleared_cels, kept_cels, cleared_list = False, set(), {}, []
    else:
        section_removed, cleared_cels, kept_cels, cleared_list = _clear_site_chrome_c(
            soup, idx, journal_statements, ojs=ojs_page
        )

    if drop_style:
        for st_el in c_by_tag.get('style', ()):
            if st_el not in cleared_cels:
                cleared_cels.add(st_el)
                cleared_list.append(st_el)
                section_removed = True

    href_cels = None
    might_rl = (b'rightslink' in rb) if rb is not None else (
        ('rightslink' in str_cache) if str_cache is not None else True
    )
    if might_rl:
        dois = None
        for link in c_by_tag.get('a', ()):
            href_raw = link.get('href')
            if not href_raw or 'rightslink' not in href_raw:
                continue
            if _is_under_cleared_c(link, cleared_cels):
                continue
            href = unquote(unquote(href_raw))
            oa = _RIGHTSLINK_OA.search(href)
            if not oa:
                continue
            if dois is None:
                dois = set()
                for meta in c_by_tag.get('meta', ()):
                    if _is_under_cleared_c(meta, cleared_cels):
                        continue
                    mn = meta.get('name') or meta.get('property') or ''
                    if mn.lower() in _DOI_META_NAMES:
                        doi = _DOI_VALUE.match((meta.get('content') or '').strip())
                        if doi:
                            dois.add(doi.group(1).lower())
            content_id = _RIGHTSLINK_CONTENT_ID.search(href)
            own = content_id and content_id.group(1).lower() in dois
            if href_cels is None:
                href_cels = {}
            href_cels[link] = 'rightslink ' + oa.group(0).replace('+', ' ') if own else 'rightslink'
            section_removed = True

    def _clear_bad(el):
        nonlocal section_removed
        if el not in cleared_cels:
            cleared_cels.add(el)
            cleared_list.append(el)
        if kept_cels:
            kept_cels.pop(el, None)
        section_removed = True

    c_by_class = idx._c_by_class
    if c_by_class:
        cls_str = idx.class_names_str
        has_div_bad = ('view-pnas-featured' in cls_str or 'component-table-of-contents' in cls_str)
        has_li_bad = ('c-article-references__item' in cls_str or 'c-article-footnote--listed__item' in cls_str)
        if has_div_bad or has_li_bad:
            for cls, els in c_by_class.items():
                if has_div_bad and ('view-pnas-featured' in cls or 'component-table-of-contents' in cls):
                    for el in els:
                        if el.tag == 'div' and not _is_under_cleared_c(el, cleared_cels):
                            _clear_bad(el)
                if has_li_bad and ('c-article-references__item' in cls or 'c-article-footnote--listed__item' in cls):
                    for el in els:
                        if el.tag == 'li' and not _is_under_cleared_c(el, cleared_cels):
                            _clear_bad(el)

    for meta in c_by_tag.get('meta', ()):
        mn = meta.get('name')
        if mn and 'citation_reference' in mn and not _is_under_cleared_c(meta, cleared_cels):
            _clear_bad(meta)

    scripts_list = c_by_tag.get('script', ())
    if scripts_list:
        might_ccb = (b'creative-commons-badge' in rb) if rb is not None else (
            ('creative-commons-badge' in str_cache) if str_cache is not None else True
        )
        if might_ccb:
            for script in scripts_list:
                st = script.text
                if st and 'creative-commons-badge' in st and not _is_under_cleared_c(script, cleared_cels):
                    _clear_bad(script)

    if c_by_class and ('media' in idx.class_names_str or 'license' in idx.class_names_str):
        might_emb = (b'embargo' in rb and b'Accepted Manuscript' in rb) if rb is not None else (
            ('embargo' in str_cache and 'Accepted Manuscript' in str_cache) if str_cache is not None else True
        )
        if might_emb:
            seen_e = set()
            for cls, els in c_by_class.items():
                if 'media' in cls or 'license' in cls:
                    for el in els:
                        if el in seen_e or el.tag != 'div' or _is_under_cleared_c(el, cleared_cels):
                            continue
                        seen_e.add(el)
                        raw_t = _itertext_c(el, cleared_cels)
                        if 'Accepted Manuscript' in raw_t and 'embargo' in raw_t:
                            if 'subscription basis' in " ".join(raw_t.split()):
                                _clear_bad(el)

    if c_by_class and 'modal' in idx.class_names_str:
        might_os = (b'open-source' in rb) if rb is not None else (
            ('open-source' in str_cache) if str_cache is not None else True
        )
        if might_os:
            seen_m = set()
            for cls, els in c_by_class.items():
                if 'modal' in cls:
                    for el in els:
                        if el in seen_m or el.tag != 'div' or _is_under_cleared_c(el, cleared_cels):
                            continue
                        seen_m.add(el)
                        raw_t = _itertext_c(el, cleared_cels)
                        if 'open-source' in raw_t and 'uses the following open-source libraries' in " ".join(raw_t.split()):
                            _clear_bad(el)

    script_cels = None
    has_comment_hint = bool(scripts_list) and (rb is None or (b'//' in rb and (b'ommons' in rb or b'omain' in rb)))
    surviving_scripts = None
    if scripts_list and (dspace_cris or dspace_angular or has_comment_hint):
        surviving_scripts = []
        for script in scripts_list:
            if _is_under_cleared_c(script, cleared_cels):
                continue
            text = script.text
            if not text:
                continue
            surviving_scripts.append((script, text))
            changed_sc = False
            if dspace_cris and 'oaire_licenseCondition' in text:
                new_t = re.sub(_LICENCE_VOCABULARY, '', text)
                if new_t != text:
                    text = new_t
                    changed_sc = True
            if dspace_angular:
                if '&q;' in text:
                    new_t = re.sub(_I18N_LABEL, '', text)
                    if new_t != text:
                        text = new_t
                        changed_sc = True
                if '":' in text or '" :' in text:
                    new_t = re.sub(_I18N_LABEL_PLAIN, '', text)
                    if new_t != text:
                        text = new_t
                        changed_sc = True
            if has_comment_hint and 'json' not in (script.get('type') or '').lower():
                if '//' in text and ('ommons' in text or 'omain' in text):
                    without, dropped = _LICENSE_IN_CODE_COMMENT.subn('\n', '\n' + text)
                    if dropped:
                        text = without[1:]
                        changed_sc = True
            if changed_sc:
                if script_cels is None:
                    script_cels = {}
                script_cels[script] = text
                section_removed = True

    if (
        rb is not None
        and str_cache is None
        and soup._extract_ops == 0
        and soup._pending_rem is None
        and not soup._has_inserts
        and not dspace_cris
        and not dspace_angular
        and not href_cels
        and not script_cels
        and not kept_cels
        and not journal_statements
    ):
        rn = soup.raw_norm_bytes_if_safe()
        if (
            rn is not None
            and b"openaccessarticleheadercontainer" not in rn
            and not _has_raw_entity_split_hint(rn)
            and (not cleared_list or not _cleared_cels_have_hint(cleared_list, cleared_cels, soup))
        ):
            try:
                raw_str = rb.decode("utf-8")
            except UnicodeDecodeError:
                raw_str = None
            if raw_str is not None:
                seed_utf8_cache(
                    raw_str,
                    rb,
                    rn if (b"\xc4\xb0" not in rb and b"\xe2\x84\xaa" not in rb) else None,
                )
                return _drop_non_statements(raw_str, raw_norm=rn)

    if surviving_scripts is None:
        sc_iter = (
            (sc, sc.text or '')
            for sc in scripts_list
            if sc.text and len(sc.text) > 8192 and not _is_under_cleared_c(sc, cleared_cels)
        )
    else:
        sc_iter = surviving_scripts
    for script, text in sc_iter:
        if script_cels and script in script_cels:
            continue
        if len(text) > 8192 and "\u0130" not in text and "\u212a" not in text:
            try:
                bn_sc = text.encode("utf-8").translate(_TRANS_LOWER, b" -")
            except UnicodeEncodeError:
                bn_sc = None
            if bn_sc is not None and not _bytes_might_have_license_or_hybrid(bn_sc, check_hybrid=True) and b"licence" not in bn_sc:
                if script_cels is None:
                    script_cels = {}
                script_cels[script] = ""
                section_removed = True

    if not drop_style:
        for st_el in c_by_tag.get('style', ()):
            text = st_el.text
            if not text or len(text) <= 8192 or _is_under_cleared_c(st_el, cleared_cels):
                continue
            if "\u0130" not in text and "\u212a" not in text:
                try:
                    bn_st = text.encode("utf-8").translate(_TRANS_LOWER, b" -")
                except UnicodeEncodeError:
                    bn_st = None
                if bn_st is not None and not _bytes_might_have_license_or_hybrid(bn_st, check_hybrid=True) and b"licence" not in bn_st:
                    if script_cels is None:
                        script_cels = {}
                    script_cels[st_el] = ""
                    section_removed = True

    if section_removed:
        c_root = soup._c_root
        if c_root is not None and not soup._has_inserts and soup._pending_rem is None:
            top_cels = (
                [el for el in cleared_list if not _is_under_cleared_c(el.getparent(), cleared_cels)]
                if len(cleared_list) > 1
                else cleared_list
            )
            saved_cleared = []
            saved_hrefs = []
            saved_scripts = []
            try:
                for cel in top_cels:
                    old_ch = list(cel)
                    old_attr = dict(cel.attrib)
                    saved_cleared.append((cel, cel.text, old_ch, old_attr))
                    for ch in old_ch:
                        cel.remove(ch)
                    if old_attr:
                        cel.attrib.clear()
                    cel.text = " ".join(kept_cels[cel]) if (kept_cels and cel in kept_cels) else None
                if href_cels:
                    for cel, new_href in href_cels.items():
                        if cel not in cleared_cels:
                            saved_hrefs.append((cel, cel.get('href')))
                            cel.set('href', new_href)
                if script_cels:
                    for cel, new_txt in script_cels.items():
                        if cel not in cleared_cels:
                            saved_scripts.append((cel, cel.text))
                            cel.text = new_txt
                page_bytes = etree.tostring(c_root, encoding="utf-8")
                page = page_bytes.decode("utf-8")
                seed_utf8_cache(page, page_bytes)
            finally:
                for cel, old_txt in saved_scripts:
                    cel.text = old_txt
                for cel, old_href in saved_hrefs:
                    if old_href is None:
                        cel.attrib.pop('href', None)
                    else:
                        cel.set('href', old_href)
                for cel, old_txt, old_ch, old_attr in saved_cleared:
                    cel.text = old_txt
                    if old_attr:
                        cel.attrib.update(old_attr)
                    for ch in old_ch:
                        cel.append(ch)
        else:
            page = _fast_decode_c_filtered_cels(soup, cleared_cels, kept_cels, href_cels, script_cels)
            if page is None:
                return page_potential_license_text(
                    str(soup), keep_site_chrome=keep_site_chrome, ojs_page=ojs_page, journal_footer=journal_footer
                )
    else:
        page = str(soup)

    if dspace_cris and 'oaire_licenseCondition' in page:
        page = re.sub(_LICENCE_VOCABULARY, '', page)
    if dspace_angular and 'dspace-angular-state' in page:
        if '&q;' in page:
            page = re.sub(_I18N_LABEL, '', page)
        if '":' in page or '" :' in page:
            page = re.sub(_I18N_LABEL_PLAIN, '', page)

    text = _drop_non_statements(page, raw_norm=soup._raw_norm)
    if journal_statements and find_normalized_license(text) is None:
        wrap = soup._wrap_c
        cleared_ids = {id(wrap(el)) for el in cleared_cels}
        kept_by_id = {id(wrap(el)): v for el, v in kept_cels.items()} if kept_cels else {}
        if (
            not _speaks_of_creative_commons_soup(soup, cleared_ids, kept_by_id)
            or _says_in_words_soup(soup, cleared_ids, kept_by_id, find_normalized_license(journal_statements[0]))
        ):
            text = f"{text}\n{journal_statements[0]}"
    return text


def page_potential_license_text_from_soup(
    soup,
    keep_site_chrome=False,
    ojs_page=False,
    journal_footer=False,
    drop_style=False,
    dspace_cris=False,
    dspace_angular=False,
    _rb=None,
):
    """Soup-native equivalent of `page_potential_license_text`, avoiding `str(soup)` +
    `lxml.html.fromstring` + XPaths + `etree.tostring`."""
    from parseland_lib.fast_soup import _fast_decode_html_filtered
    from parseland_lib.c_soup import _CSoupIndex
    idx = soup._get_index()
    if type(idx) is _CSoupIndex:
        return _page_potential_license_text_c(
            soup, idx, keep_site_chrome, ojs_page, journal_footer, drop_style, dspace_cris, dspace_angular, _rb
        )
    if not idx.by_tag:
        return _drop_non_statements(str(soup), raw_norm=soup._raw_norm)

    rb = _rb if _rb is not None else (soup.raw_bytes_if_safe() if soup._str_cache is None else None)
    str_cache = soup._str_cache

    journal_statements = [] if ojs_page or journal_footer else None
    if keep_site_chrome:
        section_removed, cleared_ids, kept_by_id, cleared_els = False, set(), {}, []
    else:
        section_removed, cleared_ids, kept_by_id, cleared_els = _clear_site_chrome_soup(
            soup, idx, journal_statements, ojs=ojs_page
        )

    if drop_style:
        for st_tag in idx.by_tag.get('style', ()):
            sid = id(st_tag)
            if sid not in cleared_ids:
                cleared_ids.add(sid)
                cleared_els.append(st_tag)
                section_removed = True

    # _keep_own_rightslink_licence
    href_overrides = None
    might_rl = (b'rightslink' in rb) if rb is not None else (
        ('rightslink' in str_cache) if str_cache is not None else True
    )
    if might_rl:
        dois = None
        for link in idx.by_tag.get('a', ()):
            if _is_under_cleared(link, cleared_ids, soup):
                continue
            href_raw = link.attrs.get('href')
            if not href_raw or 'rightslink' not in href_raw:
                continue
            href = unquote(unquote(href_raw))
            oa = _RIGHTSLINK_OA.search(href)
            if not oa:
                continue
            if dois is None:
                dois = set()
                for meta in idx.by_tag.get('meta', ()):
                    if _is_under_cleared(meta, cleared_ids, soup):
                        continue
                    ma = meta.attrs
                    if (ma.get('name') or ma.get('property') or '').lower() in _DOI_META_NAMES:
                        doi = _DOI_VALUE.match((ma.get('content') or '').strip())
                        if doi:
                            dois.add(doi.group(1).lower())
            content_id = _RIGHTSLINK_CONTENT_ID.search(href)
            own = content_id and content_id.group(1).lower() in dois
            if href_overrides is None:
                href_overrides = {}
            href_overrides[id(link)] = 'rightslink ' + oa.group(0).replace('+', ' ') if own else 'rightslink'
            section_removed = True

    # _LICENSE_BAD_SECTIONS (using O(1) index lookups!)
    def _clear_bad(el):
        nonlocal section_removed
        eid = id(el)
        if eid not in cleared_ids:
            cleared_ids.add(eid)
            cleared_els.append(el)
        if kept_by_id:
            kept_by_id.pop(eid, None)
        section_removed = True

    # 1, 6, 7, 8: class substring checks on div / li
    if idx.by_class:
        cls_str = idx.class_names_str
        has_div_bad = ('view-pnas-featured' in cls_str or 'component-table-of-contents' in cls_str)
        has_li_bad = ('c-article-references__item' in cls_str or 'c-article-footnote--listed__item' in cls_str)
        if has_div_bad or has_li_bad:
            by_class = idx.by_class
            for cls in by_class:
                if has_div_bad and ('view-pnas-featured' in cls or 'component-table-of-contents' in cls):
                    for t in by_class[cls]:
                        if t.name == 'div' and not _is_under_cleared(t, cleared_ids, soup):
                            _clear_bad(t)
                if has_li_bad and ('c-article-references__item' in cls or 'c-article-footnote--listed__item' in cls):
                    for t in by_class[cls]:
                        if t.name == 'li' and not _is_under_cleared(t, cleared_ids, soup):
                            _clear_bad(t)

    # 2: meta[contains(@name, 'citation_reference')]
    for meta in idx.by_tag.get('meta', ()):
        mn = meta.attrs.get('name')
        if mn and 'citation_reference' in mn and not _is_under_cleared(meta, cleared_ids, soup):
            _clear_bad(meta)

    # 3: script[contains(., 'creative-commons-badge')]
    scripts_list = idx.by_tag.get('script', ())
    if scripts_list:
        might_ccb = (b'creative-commons-badge' in rb) if rb is not None else (
            ('creative-commons-badge' in str_cache) if str_cache is not None else True
        )
        if might_ccb:
            for script in scripts_list:
                if not _is_under_cleared(script, cleared_ids, soup) and 'creative-commons-badge' in _script_text_soup(script):
                    _clear_bad(script)

    # 4: embargo div
    if idx.by_class and ('media' in idx.class_names_str or 'license' in idx.class_names_str):
        might_emb = (b'embargo' in rb and b'Accepted Manuscript' in rb) if rb is not None else (
            ('embargo' in str_cache and 'Accepted Manuscript' in str_cache) if str_cache is not None else True
        )
        if might_emb:
            seen_e = set()
            by_class = idx.by_class
            for cls in by_class:
                if 'media' in cls or 'license' in cls:
                    for t in by_class[cls]:
                        tid = id(t)
                        if tid in seen_e or t.name != 'div' or _is_under_cleared(t, cleared_ids, soup):
                            continue
                        seen_e.add(tid)
                        raw_t = "".join(_itertext_soup(t, cleared_ids))
                        if 'Accepted Manuscript' in raw_t and 'embargo' in raw_t:
                            if 'subscription basis' in " ".join(raw_t.split()):
                                _clear_bad(t)

    # 5: open-source modal div
    if idx.by_class and 'modal' in idx.class_names_str:
        might_os = (b'open-source' in rb) if rb is not None else (
            ('open-source' in str_cache) if str_cache is not None else True
        )
        if might_os:
            seen_m = set()
            by_class = idx.by_class
            for cls in by_class:
                if 'modal' in cls:
                    for t in by_class[cls]:
                        tid = id(t)
                        if tid in seen_m or t.name != 'div' or _is_under_cleared(t, cleared_ids, soup):
                            continue
                        seen_m.add(tid)
                        raw_t = "".join(_itertext_soup(t, cleared_ids))
                        if 'open-source' in raw_t and 'uses the following open-source libraries' in " ".join(raw_t.split()):
                            _clear_bad(t)

    # _drop_code_comments_naming_a_license + optional DSpace-CRIS / DSpace 7 script stripping
    script_overrides = None
    has_comment_hint = bool(scripts_list) and (rb is None or (b'//' in rb and (b'ommons' in rb or b'omain' in rb)))
    surviving_scripts = None
    if scripts_list and (dspace_cris or dspace_angular or has_comment_hint):
        surviving_scripts = []
        for script in scripts_list:
            if _is_under_cleared(script, cleared_ids, soup):
                continue
            text = _script_text_soup(script)
            if not text:
                continue
            surviving_scripts.append((script, text))
            changed_sc = False
            if dspace_cris and 'oaire_licenseCondition' in text:
                new_t = re.sub(_LICENCE_VOCABULARY, '', text)
                if new_t != text:
                    text = new_t
                    changed_sc = True
            if dspace_angular:
                if '&q;' in text:
                    new_t = re.sub(_I18N_LABEL, '', text)
                    if new_t != text:
                        text = new_t
                        changed_sc = True
                if '":' in text or '" :' in text:
                    new_t = re.sub(_I18N_LABEL_PLAIN, '', text)
                    if new_t != text:
                        text = new_t
                        changed_sc = True
            if has_comment_hint and 'json' not in (script.attrs.get('type') or '').lower():
                if '//' in text and ('ommons' in text or 'omain' in text):
                    without, dropped = _LICENSE_IN_CODE_COMMENT.subn('\n', '\n' + text)
                    if dropped:
                        text = without[1:]
                        changed_sc = True
            if changed_sc:
                if script_overrides is None:
                    script_overrides = {}
                script_overrides[id(script)] = text
                section_removed = True

    # Fast raw-bytes bypass: when the soup is unmutated, no rewrites/dspace/journal statements apply,
    # and NONE of the cleared sections (or their tail text) contain any license/hybrid hint,
    # decoding the original UTF-8 bytes avoids serializing the entire surviving DOM (~75% of triggered pages!).
    if (
        rb is not None
        and str_cache is None
        and soup._extract_ops == 0
        and soup._pending_rem is None
        and not soup._has_inserts
        and not dspace_cris
        and not dspace_angular
        and not href_overrides
        and not script_overrides
        and not kept_by_id
        and not journal_statements
    ):
        rn = soup.raw_norm_bytes_if_safe()
        if (
            rn is not None
            and b"openaccessarticleheadercontainer" not in rn
            and not any(h in rn for h in _RAW_ENTITY_SPLIT_HINTS)
            and (not cleared_els or not _cleared_elements_have_hint(cleared_els, cleared_ids, soup))
        ):
            try:
                raw_str = rb.decode("utf-8")
            except UnicodeDecodeError:
                raw_str = None
            if raw_str is not None:
                seed_utf8_cache(
                    raw_str,
                    rb,
                    rn if (b"\xc4\xb0" not in rb and b"\xe2\x84\xaa" not in rb) else None,
                )
                return _drop_non_statements(raw_str, raw_norm=rn)

    # Drop large hint-free <script> and <style> bodies so serialization/scanning stays compact
    if surviving_scripts is None:
        sc_iter = (
            (sc, _script_text_soup(sc))
            for sc in idx.by_tag.get('script', ())
            if not _is_under_cleared(sc, cleared_ids, soup)
        )
    else:
        sc_iter = surviving_scripts
    for script, text in sc_iter:
        if script_overrides and id(script) in script_overrides:
            continue
        if len(text) > 500 and "\u0130" not in text and "\u212a" not in text:
            try:
                bn_sc = text.encode("utf-8").translate(_TRANS_LOWER, b" -")
            except UnicodeEncodeError:
                bn_sc = None
            if bn_sc is not None and not _bytes_might_have_license_or_hybrid(bn_sc, check_hybrid=True) and b"licence" not in bn_sc:
                if script_overrides is None:
                    script_overrides = {}
                script_overrides[id(script)] = ""
                section_removed = True

    if not drop_style:
        for st_tag in idx.by_tag.get('style', ()):
            if _is_under_cleared(st_tag, cleared_ids, soup):
                continue
            text = _script_text_soup(st_tag)
            if len(text) > 500 and "\u0130" not in text and "\u212a" not in text:
                try:
                    bn_st = text.encode("utf-8").translate(_TRANS_LOWER, b" -")
                except UnicodeEncodeError:
                    bn_st = None
                if bn_st is not None and not _bytes_might_have_license_or_hybrid(bn_st, check_hybrid=True) and b"licence" not in bn_st:
                    if script_overrides is None:
                        script_overrides = {}
                    script_overrides[id(st_tag)] = ""
                    section_removed = True

    if section_removed:
        page = _fast_decode_html_filtered(soup, cleared_ids, kept_by_id, href_overrides, script_overrides)
        if page is None:
            return page_potential_license_text(
                str(soup), keep_site_chrome=keep_site_chrome, ojs_page=ojs_page, journal_footer=journal_footer
            )
    else:
        page = str(soup)

    if dspace_cris and 'oaire_licenseCondition' in page:
        page = re.sub(_LICENCE_VOCABULARY, '', page)
    if dspace_angular and 'dspace-angular-state' in page:
        if '&q;' in page:
            page = re.sub(_I18N_LABEL, '', page)
        if '":' in page or '" :' in page:
            page = re.sub(_I18N_LABEL_PLAIN, '', page)

    text = _drop_non_statements(page, raw_norm=soup._raw_norm)
    if journal_statements and find_normalized_license(text) is None and (
            not _speaks_of_creative_commons_soup(soup, cleared_ids, kept_by_id)
            or _says_in_words_soup(soup, cleared_ids, kept_by_id, find_normalized_license(journal_statements[0]))):
        text = f"{text}\n{journal_statements[0]}"
    return text


def license_search_text_from_soup(soup, resolved_url=None, ojs_page=False, journal_footer=False):
    """Soup-native equivalent of `license_search_text(str(soup), ...)` that avoids serializing
    `str(soup)` and re-parsing with lxml on the ~95%+ of pages that do not hit rare site-specific
    JSON/script extractors."""
    from parseland_lib.fast_soup import IndexedSoup
    if type(soup) is not IndexedSoup or soup.is_xml:
        return license_search_text(str(soup), resolved_url, ojs_page, journal_footer=journal_footer)

    str_cache = soup._str_cache
    rb = soup.raw_bytes_if_safe() if str_cache is None else None

    def _has_ascii(b_needle, s_needle):
        if rb is not None:
            return b_needle in rb
        if str_cache is not None:
            return s_needle in str_cache
        return True

    # 1. ScienceDirect: fast check on <script> tags when '"openAccess"' or '\"openAccess\"' might exist
    if (b'openAccess' in rb if rb is not None else ('openAccess' in str_cache if str_cache is not None else True)) and (
        _has_ascii(b'"openAccess"', '"openAccess"') or _has_ascii(b'\\"openAccess\\"', '\\"openAccess\\"')
    ):
        idx = soup._get_index()
        c_by_tag = getattr(idx, '_c_by_tag', None)
        if c_by_tag is not None:
            for sc in c_by_tag.get('script', ()):
                st = sc.text
                if st and ('"openAccess"' in st or '\\"openAccess\\"' in st):
                    sd_res = sciencedirect_article_license_text(st)
                    if sd_res is not None:
                        return sd_res
        else:
            for sc in idx.by_tag.get('script', ()):
                st = _script_text_soup(sc)
                if st and ('"openAccess"' in st or '\\"openAccess\\"' in st):
                    sd_res = sciencedirect_article_license_text(st)
                    if sd_res is not None:
                        return sd_res
        # Fallback in case "openAccess" appeared outside <script>
        sd_res = sciencedirect_article_license_text(str(soup))
        if sd_res is not None:
            return sd_res

    # 2. WEKO3 rare pages: fall back to string path; DSpace-CRIS / DSpace 7 handled soup-natively
    if _has_ascii(b'condition_setting', 'condition_setting'):
        return license_search_text(str(soup), resolved_url, ojs_page, journal_footer=journal_footer)

    dspace_cris = _has_ascii(b'oaire_licenseCondition', 'oaire_licenseCondition')
    dspace_angular = _has_ascii(b'dspace-angular-state', 'dspace-angular-state')

    # 3. IEEE Xplore
    drop_style = False
    if _has_ascii(b'xplGlobal.document.metadata=', 'xplGlobal.document.metadata='):
        idx = soup._get_index()
        ieee_open = None
        c_by_tag = getattr(idx, '_c_by_tag', None)
        sc_iter = ((sc.text for sc in c_by_tag.get('script', ())) if c_by_tag is not None
                   else (_script_text_soup(sc) for sc in idx.by_tag.get('script', ())))
        for st in sc_iter:
            if st and _IEEE_METADATA in st:
                start = st.find(_IEEE_METADATA)
                flag = _IEEE_IS_OPEN_ACCESS.search(st, start)
                if flag is not None:
                    ieee_open = (flag.group(1) == 'true')
                break
        if ieee_open is None:
            ieee_open = ieee_article_page(str(soup))
        if ieee_open is False:
            return ''
        if ieee_open:
            drop_style = True

    # 4. Taylor & Francis book
    if _has_ascii(b'q;license', 'q;license') and _has_ascii(b'taylorfrancis.com', 'taylorfrancis.com'):
        tf_res = taylorfrancis_product_license_text(str(soup))
        if tf_res is not None:
            return tf_res

    # 5. ACL Anthology
    if resolved_url and _host_in(resolved_url, ('aclanthology.org',)):
        acl_res = acl_anthology_license_text(str(soup), resolved_url)
        if acl_res is not None:
            return acl_res

    # 6. eScholarship
    if _has_ascii(b'index_digest', 'index_digest'):
        es_res = escholarship_item_license_text(str(soup), resolved_url)
        if es_res is not None:
            return es_res

    # 7. CGScholar
    if _has_ascii(b'__NUXT_DATA__', '__NUXT_DATA__') and _has_ascii(b'licenseType', 'licenseType'):
        cg_res = cgscholar_article_license_text(str(soup), resolved_url)
        if cg_res is not None:
            return cg_res

    # 8. UNSWorks
    if _has_ascii(b'&q;dc.', '&q;dc.') and (
        _has_ascii(b'dspace/core/cache/server-object', _UNSWORKS_ITEM_STATE)
        or (resolved_url and _host_in(resolved_url, _UNSWORKS_HOSTS))
    ):
        uw_res = unsworks_item_license_text(str(soup), resolved_url)
        if uw_res is not None:
            return uw_res

    return page_potential_license_text_from_soup(
        soup,
        keep_site_chrome=site_license_covers_articles(resolved_url),
        ojs_page=ojs_page,
        journal_footer=journal_footer,
        drop_style=drop_style,
        dspace_cris=dspace_cris,
        dspace_angular=dspace_angular,
        _rb=rb,
    )


# DSpace-CRIS sites keep their Angular app config in the page's TransferState JSON (<script id="dspace-angular-state">,
# `"` escaped as `&q;`). EPFL Infoscience's config, on every record page, holds the lookup table of its Unpaywall widget:
#   &q;epflUnpaywallMetadata&q;:{&q;oaire_licenseCondition&q;:{&q;cc_by&q;:&q;CC BY&q;,&q;cc_by_sa&q;:&q;CC BY-SA&q;,...,
#   &q;cc_by_nc_nd&q;:&q;CC BY-NC-ND&q;,&q;cc_0&q;:&q;CC0&q;,&q;pdm&q;:&q;PDM&q;},&q;oaire_version&q;:{...},...}
# Every licence in the list, so the whole-page search read the most specific one: every Infoscience record came out
# cc-by-nc-nd, metadata-only records included, and Walden counts a page's CC licence as an open copy (oxjob #1165,
# ticket 21970: 208,789 Infoscience pages cc-by-nc-nd; 58 of 73 sampled records have no file). A lookup table is not
# a statement. The item's own licence is the metadata field `oaire.licenseCondition` (a dot, and a list of values),
# which stays; the table is the config key with an underscore and an object of labels, and only it goes.
_LICENCE_VOCABULARY = r'(?:&(?:amp;)?q;|")oaire_licenseCondition(?:&(?:amp;)?q;|")\s*:\s*\{[^{}]*\}'


# DSpace 7 pages (Angular SSR, <script id="dspace-angular-state">) also embed the site's translation dictionary in that
# state: a label per key, among them every licence the submission form or the journal-policy widget can show:
#   &q;item.page.rights.CCBYNCND40&q;:&q;CC BY-NC-ND 4.0&q;,&q;item.page.rights.cc-by-nc-nd&q;:&q;Except as otherwise
#   noted, this item is licensed under the Attribution-NonCommercial-NoDerivatives 4.0 International&q;,
#   &q;journal.page.oapermission.license.cc-by-nc-nd&q;:&q;CC BY-NC-ND&q;,...
# Read as the record's licence they made every record of the site cc-by-nc-nd (oxjob #1165, ticket 22598: Jagiellonian
# University's RUJ, 66,870 pages with no file, the record's own dc.rights "Dodaję tylko opis bibliograficzny", i.e.
# bibliographic description only). A translation label is never the record's statement, so on a DSpace 7 page every
# label pair (a dotted key and a string) goes; that also takes the deposit agreement's text ("submission.agreement.
# content.text", which grants CC0 on the metadata at repozytorium.uw.edu.pl). The record's own fields stay: they are
# lists of value objects
# (&q;dc.rights.uri&q;:[{...&q;value&q;:&q;http://creativecommons.org/licenses/by/4.0/&q;...}]), not label strings.
# TransferState escapes & ' < > as &a; &s; &l; &g;.
_I18N_LABEL = (r'&q;[a-z][\w-]*\.(?:[\w.,-]|&s;)*&q;'
               r':&q;(?:[^&]|&[asgl];)*&q;')
# ... which newer DSpace 7 releases write as plain JSON (repozytorium.uw.edu.pl, digitalcollection.zhaw.ch,
# repositorium.uminho.pt): "item.page.rights.CCBYNCND30":"CC BY-NC-ND 3.0", "licence.cc-by-nc-nd":"CC-BY-NC-ND",
# "controlledVocabulary.dc.rights.httpscreativecommonsorglicensesby-nc-nd10":"CC BY-NC-ND 1.0: ...".
_I18N_LABEL_PLAIN = r'"[a-z][\w-]*\.[\w.,\'-]*"\s*:\s*"(?:[^"\\]|\\.)*"'


def drop_dspace_cris_licence_vocabulary(page):
    """The page without a DSpace-CRIS config's licence lookup table (Infoscience's `oaire_licenseCondition` map), and,
    on a DSpace 7 page, without its translation labels."""
    if not page:
        return page
    if 'oaire_licenseCondition' in page:
        page = re.sub(_LICENCE_VOCABULARY, '', page)
    if 'dspace-angular-state' in page:
        page = re.sub(_I18N_LABEL, '', page)
        page = re.sub(_I18N_LABEL_PLAIN, '', page)
    return page


# WEKO3 repositories (the JAIRO Cloud sites *.repo.nii.ac.jp, and repo.qst.go.jp, repository.exst.jaxa.jp, ...) put
# their search form's settings on every record page, in one attribute:
#   <div ng-init="initData({&#34;condition_setting&#34;: [... {&#34;check_val&#34;: [{&#34;contents&#34;: &#34;CC0&#34;,
#   &#34;id&#34;: &#34;license_12&#34;}, ... {&#34;contents&#34;: &#34;CC BY-NC-ND 4.0&#34;, &#34;id&#34;: &#34;license_5&#34;},
#   ...], &#34;contents&#34;: &#34;License&#34;, ...}, ...]})">
# The licence filter's option list, every licence the form offers, so the whole-page search read the most specific one:
# every WEKO3 record came out cc-by-nc-nd (690,409 *.repo.nii.ac.jp record pages with a file read cc-by-nc-nd, and
# no other licence), metadata-only records included, and Walden counts a page's CC licence as an open copy (oxjob
# #1165; #891 found it for IRDB and dropped the licence in Walden for IRDB items only). A search form is not a
# statement. The record's own licence is its file's "Creative Commons Licenses" link (<a class="creative-commons"
# href="https://creativecommons.org/licenses/by-nc-nd/3.0/deed.ja">), outside the attribute, and stays. The
# attribute's quotes are escaped (&#34;), so it ends at the first raw quote; the licence search reads BeautifulSoup's
# serialisation, which writes it in single quotes with raw double quotes inside (or, when the value holds both kinds,
# in double quotes with &quot;).
_WEKO3_SEARCH_FORM = (r'\sng-init=(?:"initData\(\{(?:&#34;|&quot;)condition_setting[^"]*"'
                      r"|'initData\(\{\"condition_setting[^']*')")


def drop_weko3_search_form(page):
    """The page without a WEKO3 search form's settings attribute (its licence filter lists every licence)."""
    if not page or 'condition_setting' not in page:
        return page
    return re.sub(_WEKO3_SEARCH_FORM, '', page)


# eScholarship (escholarship.org) item pages hold the item in the page's JSON with its own licence, alphabetical keys:
#   "genre":"article","id":"53f3s8gg","index_digest":"...",...,"published":"2017","rights":null
# and, in the same JSON, the journal's navigation: every issue with ITS licence ("attrs":{...,"rights":"https://
# creativecommons.org/licenses/by-nc-nd/4.0/"}). Read anywhere, an issue's licence licensed an item that has none
# (#2239, round 8: check1 dfd279ce, "rights":null, read as cc-by-nc-nd). The item's own field is its licence; the
# page prints it as its "c-pubinfo__license" link.
_ESCHOLARSHIP_ITEM_RIGHTS = re.compile(
    r'"genre":"[^"]*","id":"[0-9a-z]{8}","index_digest":"[^"]*",(?:"[a-z_]+":(?:null|"[^"]*"|-?\d+),){0,10}?'
    r'"rights":(null|"[^"]*")')


def escholarship_item_license_text(page, resolved_url=None):
    """The eScholarship item's own licence (its "rights" address), or '' when it states none.

    None when the page is not an eScholarship item page, so other pages keep the whole-page search.
    """
    if not page or '"index_digest":' not in page or not (
            'escholarship.org' in page or (resolved_url and _host_in(resolved_url, ('escholarship.org',)))):
        return None
    rights = _ESCHOLARSHIP_ITEM_RIGHTS.search(page)
    if rights is None:
        return None
    return '' if rights.group(1) == 'null' else rights.group(1).strip('"')


# The ACL Anthology (aclanthology.org) states its licence once, in the site footer, by year of publication:
#   "Materials prior to 2016 here are licensed under the <a ...>Creative Commons Attribution-NonCommercial-ShareAlike
#   3.0 International License</a>. Permission is granted to make copies for the purposes of teaching and research.
#   Materials published in or after 2016 are licensed on a <a ...>Creative Commons Attribution 4.0 International
#   License</a>."
# It is a whole-site statement like those of SITE_LICENSE_HOSTS (pdf.py), but keeping the footer whole cannot work: it
# names both licences on every page. So the paper's own year (citation_publication_date) picks the sentence, and only
# that sentence is read (#2239, round 3: every labelled page is cc-by, all from 2016 on). Nothing else on the page
# licenses the paper: an abstract that says "we release the corpus under CC BY-SA" is about the corpus.
_ACL_YEAR_SENTENCE = re.compile(
    r"\bmaterials\s+(?:prior\s+to|published\s+(in\s+or\s+after))\s+((?:19|20)\d\d)\b(?:[^.]|\.(?=\S)){0,300}",
    re.IGNORECASE)
_LEADING_YEAR = re.compile(r"\s*((?:19|20)\d\d)(?!\d)")


def acl_anthology_license_text(page, resolved_url):
    """The ACL Anthology footer sentence that licenses the paper's year of publication; '' when the page gives no
    year or its footer has no sentence for that year.

    None when the page is not on aclanthology.org, so other pages keep the whole-page search.
    """
    if not resolved_url or not _host_in(resolved_url, ('aclanthology.org',)):
        return None
    tree = get_tree(page)
    if tree is None:
        return None
    year = None
    for meta in tree.iter('meta'):
        if (meta.get('name') or '').lower() == 'citation_publication_date':
            leading_year = _LEADING_YEAR.match(meta.get('content') or '')
            if leading_year:
                year = int(leading_year.group(1))
                break
    if year is None:
        return ''
    for footer in tree.iter('footer'):
        for sentence in _ACL_YEAR_SENTENCE.finditer(re.sub(r"\s+", " ", " ".join(footer.itertext()))):
            if (year >= int(sentence.group(2))) == bool(sentence.group(1)):  # group 1: "in or after"
                return sentence.group(0)
    return ''


# Taylor & Francis book pages (taylorfrancis.com) keep the product in Angular TransferState JSON, `"` escaped as `&q;`,
# and state the product's own licence once there:
#   &q;license&q;:{&q;type&q;:&q;open-access&q;,&q;description&q;:...,&q;location&q;:&q;http://creativecommons.org/licenses/by-nc-nd/4.0&q;}
# or &q;license&q;:null. The same JSON holds the chapter's subject keywords and text, so the whole-page search read a
# keyword ("Creative Commons Attribution ShareAlike") or a sentence ("... into the public domain") as the licence
# (oxjob #1809 pilot: 3 of 3,016 pages; the 37 right licences there all came from the object). Pages that hold several
# objects repeat the same one (8 of 372 sampled).
_TF_LICENSE = re.compile(r'&q;license&q;:(null|\{[^{}]*\})')


def taylorfrancis_product_license_text(page):
    """The T&F product's own licence statement (its licence object, quotes decoded), or '' when it is null.

    None when the page is not a T&F page carrying that object, so other pages keep the whole-page search.
    """
    if not page or '&q;license&q;:' not in page or 'taylorfrancis.com' not in page:
        return None
    m = _TF_LICENSE.search(page)
    if m is None:
        return None
    return '' if m.group(1) == 'null' else m.group(1).replace('&q;', '"')


# UNSWorks (unsworks.unsw.edu.au, UNSW's DSpace 7 repository) keeps the item's metadata in Angular TransferState JSON,
# `"` escaped as `&q;`, one array of values per field:
#   &q;dc.rights&q;:[{&q;uuid&q;:...,&q;value&q;:&q;CC-BY&q;,...}]          (or "CC BY-NC-ND 3.0", "No Licence")
#   &q;dc.rights.uri&q;:[{...,&q;value&q;:&q;https://creativecommons.org/licenses/by/4.0/&q;,...}]
#   &q;dcterms.license&q;:[{...,&q;value&q;:&q;https://creativecommons.org/licenses/by-nc-nd/3.0/au/&q;,...}]
# dcterms.license is not the item's licence: it reads by-nc-nd/3.0/au on items whose dc.rights says CC BY or
# "No Licence" (oxjob #1096, ZD 7949: 4 of 5 item pages fetched 17 Nov 2026 carry it, CC BY and "No Licence" items
# alike; the item's OAI record and its PDF cover state the dc.rights licence). The whole-page search read it as the
# licence: CC BY items and IEEE / ACS accepted manuscripts marked "No Licence" became cc-by-nc-nd (about 290 such
# "No Licence" copies served on 17 Nov). So only the item's own dc.rights and dc.rights.uri values are read.
_UNSWORKS_HOSTS = ('unsworks.unsw.edu.au',)
_UNSWORKS_ITEM_STATE = 'unsworks.unsw.edu.au/server/api/core/items/'
_DSPACE7_RIGHTS = r'&q;dc\.rights(?:\.uri)?&q;:\[([^\]]*)\]'  # pattern strings (re caches them)
_DSPACE7_VALUE = r'&q;value&q;:&q;(.*?)&q;'


def unsworks_item_license_text(page, resolved_url=None):
    """The UNSWorks item's own licence statement (its dc.rights and dc.rights.uri values), '' when it has none.

    None when the page is not a UNSWorks item page, so other pages keep the whole-page search. Stored pages often
    carry the handle.net address or none, so the item state in the page identifies UNSWorks too.
    """
    if not page or '&q;dc.' not in page:
        return None
    if _UNSWORKS_ITEM_STATE not in page and not (resolved_url and _host_in(resolved_url, _UNSWORKS_HOSTS)):
        return None
    return ' '.join(value for field in re.finditer(_DSPACE7_RIGHTS, page)
                    for value in re.findall(_DSPACE7_VALUE, field.group(1)))


_BRONZE_URL_SNIPPET_PATTERNS = tuple(
    (s, hint, re.compile(p, re.IGNORECASE | re.DOTALL))
    for s, hint, p in (
        ('sciencedirect.com/', b'open archive', '<div class="OpenAccessLabel">open archive</div>'),
        ('sciencedirect.com/', b'pdf-download-label', r'<span[^>]*class="[^"]*pdf-download-label[^"]*"[^>]*>Download PDF</span>'),
        ('sciencedirect.com/', b'-button-text', r'<span class="primary-cta-button-text|link-button-text">View\s*<strong>PDF</strong></span>'),
        ('onlinelibrary.wiley.com', b'doi-access', '<div[^>]*class="doi-access"[^>]*>Free Access</div>'),
        ('openedition.org', b'img-freemium', r'<span[^>]*id="img-freemium"[^>]*></span>'),
        ('openedition.org', b'img-openaccess', r'<span[^>]*id="img-openaccess"[^>]*></span>'),
        ('microbiologyresearch.org', b'accesstext', r'<span class="accesstext">(?:</span>)?Free'),
        ('journals.lww.com', b'-article-indicators-free', r'<li[^>]*id="[^"]*-article-indicators-free"[^>]*>'),
        ('ashpublications.org', b'icon-availability_free', r'<i[^>]*class="[^"]*icon-availability_free'),
        ('academic.oup.com', b'icon-availability_free', r'<i[^>]*class="[^"]*icon-availability_free'),
        ('publications.aap.org', b'icon-availability_free', r'<i[^>]*class="[^"]*icon-availability_free'),
        ('degruyter.com/', b'free access', '<span>Free Access</span>'),
        ('degruyter.com/', b'data-accessrestricted', 'data-accessrestricted="false"'),
        ('practicalactionpublishing.com', b'open-access-icon', r'<img [^>]*class="open-access-icon"'),
        ('iucnredlist.org', None, r'<title>'),
    )
)
_BRONZE_NEJM_RE = re.compile('<meta content="yes" name="evt-free"', re.IGNORECASE | re.DOTALL)
_BRONZE_ACCESS_ICON_RE = re.compile(r'<img[^>]*class="[^"]*accessIconLocation', re.IGNORECASE | re.DOTALL)
_BRONZE_ELSEVIER_ARCHIVE_RE = re.compile(
    r'<span[^>]*class="[^"]*article-header__access[^"]*"[^>]*>Open Archive</span>', re.IGNORECASE | re.DOTALL
)
_BRONZE_CITATION_PDF_RE = re.compile(
    r'^https?://www\.sciencedirect\.com/science/article/pii/S[0-9X]+/pdf(?:ft)?\?md5=[0-9a-f]+.*[0-9x]+-main.pdf$',
    re.IGNORECASE | re.DOTALL,
)

_HYBRID_URL_SNIPPET_PATTERNS = tuple(
    (s, hint, re.compile(p, re.IGNORECASE | re.DOTALL))
    for s, hint, p in (
        ('projecteuclid.org/', b'open access', '<strong>Full-text: Open access</strong>'),
        ('sciencedirect.com/', b'openaccesslabel', '<div class="OpenAccessLabel">open access</div>'),
        ('journals.ametsoc.org/', b'access_free.gif', r'src="/templates/jsp/_style2/_ams/images/access_free\.gif"'),
        ('apsjournals.apsnet.org', b'open-access-icon.png', r'src="/products/aps/releasedAssets/images/open-access-icon\.png"'),
        ('psychiatriapolska.pl', b'is an open access journal:', 'is an Open Access journal:'),
        ('journals.lww.com', b'ejp-indicator--free', '<span class="[^>]*ejp-indicator--free'),
        ('journals.lww.com', b'icon-access-open.gif', r'<img[^>]*src="[^"]*/icon-access-open\.gif"[^>]*>'),
        ('iospress.com', b'openaccess_icon.png', r'<img[^>]*src="[^"]*/img/openaccess_icon.png[^"]*"[^>]*>'),
        ('rti.org/', b'open access', r'</svg>[^<]*Open Access[^<]*</span>'),
        ('cambridge.org/', b'open-access', r'<span[^>]*class="open-access"[^>]*>Open access</span>'),
    )
)
_BACKUP_HYBRID_URL_SNIPPET_PATTERNS = (
    ('degruyter.com/', b'open access', re.compile('<span>Open Access</span>', re.IGNORECASE | re.DOTALL)),
)
_HYBRID_OXFORD_RE = re.compile("<i class='icon-availability_open'", re.IGNORECASE | re.DOTALL)
_HYBRID_IEEE_OA_RE = re.compile(r'"isOpenAccess":true', re.IGNORECASE | re.DOTALL)
_HYBRID_IEEE_FLAG_RE = re.compile(r'"openAccessFlag":"yes"', re.IGNORECASE | re.DOTALL)
_HYBRID_RSC_RE = re.compile("/open_access_blue.png", re.IGNORECASE | re.DOTALL)
_HYBRID_CUP_RE = re.compile('<span class="icon access open-access cursorDefault">', re.IGNORECASE | re.DOTALL)
_HYBRID_WILEY_RE = re.compile(r'<div[^>]*class="doi-access"[^>]*>Open Access</div>', re.IGNORECASE | re.DOTALL)


def _soup_has_tag_class(idx, tag_name, class_sub_lower, text_lower=None):
    """Fast O(classes) DOM guard: True if any `<tag_name>` has a class containing
    `class_sub_lower` (case-insensitive) and, if given, exact lowercase text `text_lower`."""
    if not idx.by_class or class_sub_lower not in idx.class_names_lower:
        return False
    by_class = idx.by_class
    for c in by_class:
        if class_sub_lower in c.lower():
            for t in by_class[c]:
                if tag_name is None or t.name == tag_name:
                    if text_lower is None or t.get_text().lower() == text_lower:
                        return True
    return False


def _soup_match_tag_class(idx, tag_name, class_sub_lower, pattern, text_lower=None):
    """Match `pattern` directly against serialized candidate tag(s) without `str(soup)`."""
    if not idx.by_class or class_sub_lower not in idx.class_names_lower:
        return False
    seen = set()
    by_class = idx.by_class
    for c in by_class:
        if class_sub_lower in c.lower():
            for t in by_class[c]:
                if tag_name is None or t.name == tag_name:
                    tid = id(t)
                    if tid in seen:
                        continue
                    seen.add(tid)
                    if text_lower is not None and t.get_text().lower() != text_lower:
                        continue
                    if pattern.search(str(t)):
                        return True
    return False


def _soup_has_tag_id(idx, tag_name, id_sub_lower):
    if not idx.by_id or id_sub_lower not in idx.id_names_lower:
        return False
    by_id = idx.by_id
    for idv in by_id:
        if id_sub_lower in idv.lower():
            for t in by_id[idv]:
                if tag_name is None or t.name == tag_name:
                    return True
    return False


def _soup_match_tag_id(idx, tag_name, id_sub_lower, pattern):
    """Match `pattern` directly against serialized candidate tag(s) by id without `str(soup)`."""
    if not idx.by_id or id_sub_lower not in idx.id_names_lower:
        return False
    by_id = idx.by_id
    for idv in by_id:
        if id_sub_lower in idv.lower():
            for t in by_id[idv]:
                if tag_name is None or t.name == tag_name:
                    if pattern.search(str(t)):
                        return True
    return False


def _bronze_dom_match(soup, hint, pattern):
    """Direct per-tag match for `_BRONZE_URL_SNIPPET_PATTERNS` returning True/False, or None to fall back to `str(soup)`."""
    idx = soup._get_index()
    if hint == b'open archive':
        return _soup_match_tag_class(idx, 'div', 'openaccesslabel', pattern, 'open archive')
    if hint == b'pdf-download-label':
        return _soup_match_tag_class(idx, 'span', 'pdf-download-label', pattern, 'download pdf')
    if hint == b'-button-text':
        return (
            _soup_match_tag_class(idx, 'span', 'primary-cta-button-text', pattern)
            or _soup_match_tag_class(idx, 'span', 'link-button-text', pattern)
        )
    if hint == b'doi-access':
        return _soup_match_tag_class(idx, 'div', 'doi-access', pattern, 'free access')
    if hint == b'img-freemium':
        return _soup_match_tag_id(idx, 'span', 'img-freemium', pattern)
    if hint == b'img-openaccess':
        return _soup_match_tag_id(idx, 'span', 'img-openaccess', pattern)
    if hint == b'icon-availability_free':
        return _soup_match_tag_class(idx, 'i', 'icon-availability_free', pattern)
    if hint == b'-article-indicators-free':
        return _soup_match_tag_id(idx, 'li', '-article-indicators-free', pattern)
    if hint == b'data-accessrestricted':
        return bool(idx.by_attr_val.get(('data-accessrestricted', 'false')))
    if hint == b'free access':
        for sp in idx.by_tag.get('span', ()):
            if not sp.attrs and sp.get_text().lower() == 'free access':
                if pattern.search(str(sp)):
                    return True
        return False
    if hint == b'open-access-icon':
        return _soup_match_tag_class(idx, 'img', 'open-access-icon', pattern)
    if hint is None:
        return any(pattern.search(str(t)) for t in idx.by_tag.get('title', ()))
    return None


def _hybrid_dom_match(soup, hint, pattern):
    """Direct per-tag match for `_HYBRID_URL_SNIPPET_PATTERNS` returning True/False, or None to fall back to `str(soup)`."""
    idx = soup._get_index()
    if hint == b'openaccesslabel':
        return _soup_match_tag_class(idx, 'div', 'openaccesslabel', pattern, 'open access')
    if hint == b'ejp-indicator--free':
        return _soup_match_tag_class(idx, 'span', 'ejp-indicator--free', pattern)
    if hint == b'open-access':
        return _soup_match_tag_class(idx, 'span', 'open-access', pattern, 'open access')
    if hint == b'icon-access-open.gif':
        for img in idx.by_tag.get('img', ()):
            src = img.attrs.get('src')
            if src and 'icon-access-open.gif' in src.lower() and pattern.search(str(img)):
                return True
        return False
    if hint == b'openaccess_icon.png':
        for img in idx.by_tag.get('img', ()):
            src = img.attrs.get('src')
            if src and 'openaccess_icon.png' in src.lower() and pattern.search(str(img)):
                return True
        return False
    return None


def detect_bronze(soup, resolved_url):
    from parseland_lib.fast_soup import IndexedSoup
    from parseland_lib.publisher.parsers.nejm import NewEnglandJournalOfMedicine
    from parseland_lib.publisher.parsers.elsevier_bv import ElsevierBV
    is_indexed = type(soup) is IndexedSoup
    page = soup._str_cache if is_indexed else None

    def _get_page():
        nonlocal page
        if page is None:
            page = str(soup)
        return page

    def _might_have(hint):
        if page is not None or not is_indexed or hint is None:
            return True
        return soup.raw_might_contain_ci(hint)

    open_version_string = None
    resolved_lower = resolved_url.lower()
    for url_snippet, hint, pattern in _BRONZE_URL_SNIPPET_PATTERNS:
        if url_snippet in resolved_lower:
            if page is None and is_indexed:
                dm = _bronze_dom_match(soup, hint, pattern)
                if dm is True:
                    open_version_string = "open (via free article)"
                    break
                if dm is False:
                    continue
            if _might_have(hint) and pattern.search(_get_page()):
                open_version_string = "open (via free article)"
                break

    if not open_version_string:
        if NewEnglandJournalOfMedicine(soup).is_publisher_specific_parser():
            if page is None and is_indexed:
                matched_nejm = any(
                    _BRONZE_NEJM_RE.search(str(m))
                    for m in soup._get_index().by_attr_val.get(('name', 'evt-free'), ())
                    if m.name == 'meta'
                )
            else:
                matched_nejm = _might_have(b'evt-free') and bool(_BRONZE_NEJM_RE.search(_get_page()))
            if matched_nejm:
                open_version_string = "open (via free article)"
        else:
            dc_pubs = soup.find_all('meta', {'name': 'dc.Publisher'})
            if dc_pubs:
                # Check if any dc.Publisher is UChicago (or has None content, preserving lambda error behavior)
                uchicago_possible = False
                for m in dc_pubs:
                    c = m.get('content')
                    if c is None or 'university of chicago press' in c.lower():
                        uchicago_possible = True
                        break
                if uchicago_possible:
                    if page is None and is_indexed:
                        matched_icon = _soup_match_tag_class(soup._get_index(), 'img', 'accessiconlocation', _BRONZE_ACCESS_ICON_RE)
                    else:
                        matched_icon = _might_have(b'accessiconlocation') and bool(_BRONZE_ACCESS_ICON_RE.search(_get_page()))
                    if matched_icon and soup.find('meta', {'name': 'dc.Publisher', 'content': lambda x: 'university of chicago press' in x.lower()}):
                        open_version_string = "open (via free article)"
            if not open_version_string and ElsevierBV(soup).is_publisher_specific_parser():
                if page is None and is_indexed:
                    matched_ea = _soup_match_tag_class(soup._get_index(), 'span', 'article-header__access', _BRONZE_ELSEVIER_ARCHIVE_RE, 'open archive')
                else:
                    matched_ea = _might_have(b'article-header__access') and bool(_BRONZE_ELSEVIER_ARCHIVE_RE.search(_get_page()))
                if matched_ea:
                    open_version_string = "open (via free article)"

    if not open_version_string:
        citation_pdf_link = get_pdf_in_meta(page, soup=soup)

        if citation_pdf_link and citation_pdf_link.href:
            if _BRONZE_CITATION_PDF_RE.search(citation_pdf_link.href):
                open_version_string = "open (via free article)"

    return open_version_string


def detect_hybrid(soup, license_search_substr, resolved_url):
    from parseland_lib.fast_soup import IndexedSoup
    from parseland_lib.publisher.parsers.cup import CUP
    from parseland_lib.publisher.parsers.ieee import IEEE
    from parseland_lib.publisher.parsers.oxford import Oxford
    from parseland_lib.publisher.parsers.rsc import RSC
    from parseland_lib.publisher.parsers.wiley import Wiley

    is_indexed = type(soup) is IndexedSoup
    page = soup._str_cache if is_indexed else None

    def _get_page():
        nonlocal page
        if page is None:
            page = str(soup)
        return page

    def _might_have(hint):
        if page is not None or not is_indexed or hint is None:
            return True
        return soup.raw_might_contain_ci(hint)

    open_version_string, license = None, None
    resolved_lower = resolved_url.lower()
    for url_snippet, hint, pattern in _HYBRID_URL_SNIPPET_PATTERNS:
        if url_snippet in resolved_lower:
            if page is None and is_indexed:
                dm = _hybrid_dom_match(soup, hint, pattern)
                if dm is True:
                    open_version_string = "open (via page says Open Access)"
                    license = "unspecified-oa"
                    break
                if dm is False:
                    continue
            if _might_have(hint) and pattern.search(_get_page()):
                open_version_string = "open (via page says Open Access)"
                license = "unspecified-oa"
                break

    # should probably defer to scraped license for all publishers, but don't want to rock the boat yet
    if not license:
        for url_snippet, hint, pattern in _BACKUP_HYBRID_URL_SNIPPET_PATTERNS:
            if url_snippet in resolved_lower:
                if page is None and is_indexed:
                    matched_bk = any(
                        not sp.attrs and sp.get_text().lower() == 'open access' and pattern.search(str(sp))
                        for sp in soup._get_index().by_tag.get('span', ())
                    )
                else:
                    matched_bk = _might_have(hint) and bool(pattern.search(_get_page()))
                if matched_bk:
                    open_version_string = "open (via page says Open Access)"
                    license = "unspecified-oa"
                    break

    # Oxford.is_publisher_specific_parser() raises UnusualTrafficError on blocked pages; keep calling it unconditionally.
    is_oxford = Oxford(soup).is_publisher_specific_parser()
    if not license:
        matched_pub = False
        if _might_have(b"/accessoa.png") and _ACCESS_OA_RE.search(_get_page()):
            matched_pub = True
        elif is_oxford and (
            _soup_match_tag_class(soup._get_index(), 'i', 'icon-availability_open', _HYBRID_OXFORD_RE)
            if (page is None and is_indexed)
            else (_might_have(b"icon-availability_open") and bool(_HYBRID_OXFORD_RE.search(_get_page())))
        ):
            matched_pub = True
        elif IEEE(soup).is_publisher_specific_parser() and (
            (_might_have(b"isopenaccess") and _HYBRID_IEEE_OA_RE.search(_get_page()))
            or (_might_have(b"openaccessflag") and _HYBRID_IEEE_FLAG_RE.search(_get_page()))
        ):
            matched_pub = True
        elif RSC(soup).is_publisher_specific_parser() and _might_have(b"/open_access_blue.png") and _HYBRID_RSC_RE.search(_get_page()):
            matched_pub = True
        elif CUP(soup).is_publisher_specific_parser() and (
            _soup_match_tag_class(soup._get_index(), 'span', 'cursordefault', _HYBRID_CUP_RE)
            if (page is None and is_indexed)
            else (_might_have(b"cursordefault") and bool(_HYBRID_CUP_RE.search(_get_page())))
        ):
            matched_pub = True
        elif Wiley(soup).is_publisher_specific_parser() and (
            _soup_match_tag_class(soup._get_index(), 'div', 'doi-access', _HYBRID_WILEY_RE, 'open access')
            if (page is None and is_indexed)
            else (_might_have(b"doi-access") and bool(_HYBRID_WILEY_RE.search(_get_page())))
        ):
            matched_pub = True

        if matched_pub:
            open_version_string = "open (via page says Open Access)"
            license = "unspecified-oa"

    # Look for more license-like patterns that make this a hybrid location.
    # Extract the specific license if present.

    if license_search_substr and trust_publisher_license(resolved_url):
        use_bytes = ("\u0130" not in license_search_substr and "\u212a" not in license_search_substr)
        if use_bytes:
            lss_b = encode_utf8_lower_cached(license_search_substr)
            if lss_b is None:
                use_bytes = False
        if use_bytes:
            p0, p1, p2, p3, p4, p5, p6, p7 = _HYBRID_LICENSE_PATTERNS
            has_wp = None
            # 0: creativecommons.org/licenses/
            if b"creativecommons.org/licenses/" in lss_b:
                m = p0[4].search(license_search_substr)
                if m:
                    normalized_license = find_normalized_license(m.group(1))
                    license = normalized_license or 'unspecified-oa'
                    open_version_string = 'open (via page says license)' if normalized_license else 'open (via page says Open Access)'
            # 1, 2: which permits
            if b"which permits" in lss_b:
                has_wp = True
                for pat_t in (p1, p2):
                    if pat_t[1] in lss_b:
                        m = pat_t[4].search(license_search_substr)
                        if m:
                            normalized_license = find_normalized_license(m.group(1))
                            license = normalized_license or 'unspecified-oa'
                            open_version_string = 'open (via page says license)' if normalized_license else 'open (via page says Open Access)'
            else:
                has_wp = False
            # 3: where it is permissible
            if p3[0] in lss_b and p3[1] in lss_b:
                m = p3[4].search(license_search_substr)
                if m:
                    normalized_license = find_normalized_license(m.group(1))
                    license = normalized_license or 'unspecified-oa'
                    open_version_string = 'open (via page says license)' if normalized_license else 'open (via page says Open Access)'
            # 4: which permits
            if has_wp and p4[1] in lss_b:
                m = p4[4].search(license_search_substr)
                if m:
                    normalized_license = find_normalized_license(m.group(1))
                    license = normalized_license or 'unspecified-oa'
                    open_version_string = 'open (via page says license)' if normalized_license else 'open (via page says Open Access)'
            # 5: openaccess-articleheadercontainer
            if p5[0] in lss_b and p5[1] in lss_b:
                m = p5[4].search(license_search_substr)
                if m:
                    normalized_license = find_normalized_license(m.group(1))
                    license = normalized_license or 'unspecified-oa'
                    open_version_string = 'open (via page says license)' if normalized_license else 'open (via page says Open Access)'
            # 6: this article is published under the creative commons ... licence
            if p6[0] in lss_b and p6[1] in lss_b:
                m = p6[4].search(license_search_substr)
                if m:
                    normalized_license = find_normalized_license(m.group(1))
                    license = normalized_license or 'unspecified-oa'
                    open_version_string = 'open (via page says license)' if normalized_license else 'open (via page says Open Access)'
            # 7: , which permits 
            if has_wp and p7[0] in lss_b and p7[1] in lss_b:
                m = p7[4].search(license_search_substr)
                if m:
                    normalized_license = find_normalized_license(m.group(1))
                    license = normalized_license or 'unspecified-oa'
                    open_version_string = 'open (via page says license)' if normalized_license else 'open (via page says Open Access)'
        else:
            lss_lower = license_search_substr.lower()
            for _r1b, _r2b, req1, req2, pattern in _HYBRID_LICENSE_PATTERNS:
                if req1 in lss_lower and req2 in lss_lower:
                    m = pattern.search(license_search_substr)
                    if m:
                        normalized_license = find_normalized_license(m.group(1))
                        license = normalized_license or 'unspecified-oa'
                        if normalized_license:
                            open_version_string = 'open (via page says license)'
                        else:
                            open_version_string = 'open (via page says Open Access)'

    return open_version_string, license

def detect_sd_author_manuscript(soup):
    from parseland_lib.fast_soup import IndexedSoup
    if type(soup) is IndexedSoup:
        mp = soup._get_index().manuscript_parents
        if not mp:
            return None
        seen = set()
        for t in mp:
            cur = t
            while cur is not None and cur is not soup:
                cid = id(cur)
                if cid in seen:
                    break
                seen.add(cid)
                txt = cur.get_text()
                if txt == 'View Open Manuscript':
                    return 'open (author manuscript)'
                if len(txt) > 20:
                    break
                cur = cur.parent
        return None
    if 'View Open Manuscript' not in soup.get_text():
        return None
    if bool(soup.find(lambda tag: tag.text == 'View Open Manuscript')):
        return 'open (author manuscript)'

    return None


# Common Ground Research Networks article pages (cgscholar.com, DOIs 10.18848/...) are Nuxt pages: the article, with its
# own licence, is one object in the page's __NUXT_DATA__ array, every value an index into that array:
#   {"id":..,"title":..,"doi":..,"copyrightStatement":19,"licenseType":20,..,"journalAccessModel":28,..}
#   ... "© 2026 Common Ground Research Networks. All rights reserved.","all_rights_reserved", ...
# licenseType is "all_rights_reserved" on a subscription article (its PDF is for sale), "cc_by_nc_nd" or "cc_by_4" on an
# open one. The same array holds the site's label list for every licence on offer ("Gold Open Access (CC-BY)", "Open
# Access (CC-BY-NC-ND)"), on every page, so the whole-page search read cc-by-nc-nd on paywalled articles in hybrid
# journals: 5 of 8 sampled cc-by-nc-nd works were all_rights_reserved with a priced PDF (oxjob #1168, 21 Nov 2026;
# tickets 27748, 28098). The article's licenseType is its licence.
_NUXT_DATA = r'<script\b[^>]*\bid="__NUXT_DATA__"[^>]*>(.*?)</script\s*>'
_CGSCHOLAR_LICENSE_VERSION = r'(?:_\d+(?:_\d+)?)+$'


def cgscholar_article_license_text(page, resolved_url=None):
    """The Common Ground article's own licence, in words ("CC BY-NC-ND"), or '' when its licenseType is
    all_rights_reserved or empty.

    None when the page is not a cgscholar.com article page carrying that object, so other pages keep the whole-page
    search.
    """
    if not page or '"licenseType"' not in page or '__NUXT_DATA__' not in page or not (
            'cgscholar.com' in page or (resolved_url and _host_in(resolved_url, ('cgscholar.com',)))):
        return None
    m = re.search(_NUXT_DATA, page, re.DOTALL)
    if m is None:
        return None
    try:
        data = json.loads(m.group(1))
    except ValueError:
        return None
    if not isinstance(data, list):
        return None
    for item in data:
        if not (isinstance(item, dict) and 'licenseType' in item and 'doi' in item and 'journalAccessModel' in item):
            continue
        ref = item['licenseType']
        value = data[ref] if isinstance(ref, int) and 0 <= ref < len(data) else ref
        if value is None or value == '':
            return ''
        if not isinstance(value, str):
            continue
        value = value.strip().lower()
        if value in ('all_rights_reserved', 'none', 'copyright'):
            return ''
        words = re.sub(_CGSCHOLAR_LICENSE_VERSION, '', value).split('_')
        if words[0] == 'cc' and len(words) > 1:
            return 'CC ' + '-'.join(words[1:]).upper()
        return value.replace('_', ' ')
    return None
