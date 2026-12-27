from urllib.parse import unquote
from parseland_lib import soup_index as _sx
import re
import unicodedata
from urllib.parse import urlparse, urljoin


from parseland_lib.legacy_parse_utils.strings import caseless_ascii_text, caseless_ascii_bytes, ascii_bytes, own_tree_and_source, shared_tree_and_source, shared_tree_ready, head_elements, literal_in_source, decode_escaped_href, \
    normalized_strings_equal, strip_jsessionid_from_url, get_tree

repo_dont_scrape_list = [
    "ncbi.nlm.nih.gov",
    "europepmc.org",
    "/europepmc/",
    "pubmed",
    "elar.rsvpu.ru",  # these ones based on complaint in email
    "elib.uraic.ru",
    "elar.usfeu.ru",
    "elar.urfu.ru",
    "elar.uspu.ru"]


class DuckLink(object):
    """A link found somewhere other than an <a> element's own attributes (meta tag, script, button, a pdf-download
    container). find_pdf_link reads these beside lxml <a> elements, so a DuckLink answers the element questions it
    asks: no child images, no attributes. Without them, an OJS PDF-viewer page whose download link sits in a
    pdf-download container with a non-English label errored the whole page (Sentry PARSELAND-4; oxjob #1809).
    """

    def __init__(self, href, anchor):
        self.href = href
        self.anchor = anchor
        self.attrib = {}

    def findall(self, path):
        return []


def transform_pdf_url(url, html_str):
    transformations = [
        (r'(https?://[\w\.]*onlinelibrary\.wiley\.com/doi/)pdf(/.+)',
         r'\1pdfdirect\2'),
        (r'(^https?://drops\.dagstuhl\.de/.*\.pdf)/$', r'\1'),
        (r'^(https?://repository\.ubn\.ru\.nl/bitstream/)(\d+.*\.pdf)$',
         r'\1handle/\2'),
        (r'^http://(journal\.nileuniversity\.edu\.ng/?.*)',
         r'https://\1'),
        (r'^http://virginialibrariesjournal\.org//articles',
         r'http://virginialibrariesjournal.org/articles'),
        (r'^http://www.(ecologyandsociety.org/.*.pdf)',
         r'https://www.\1'),
        (r'^https?://recyt\.fecyt\.es/index\.php/EPI/article/view/',
         lambda m: m.group(0).replace('/article/view/',
                                      '/article/download/')),
        (r'^https?://(www\.)?mitpressjournals\.org/doi/full/10\.',
         lambda m: m.group(0).replace('/doi/full/', '/doi/pdf/')),
        (r'^https?://(www\.)?journals\.uchicago\.edu/doi/full/10\.',
         lambda m: m.group(0).replace('/doi/full/', '/doi/pdf/')),
        (r'^https?://(www\.)?ascopubs\.org/doi/full/10\.',
         lambda m: m.group(0).replace('/doi/full/', '/doi/pdfdirect/')),
        (r'^https?://(www\.)?ahajournals\.org/doi/reader/10\.',
         lambda m: m.group(0).replace('/doi/reader/', '/doi/pdf/')),
        (r'^https?://(www\.)?journals\.sagepub\.com/doi/reader/10\.',
         lambda m: m.group(0).replace('/doi/reader/', '/doi/pdf/')),
        (r'^https?://(www\.)?tandfonline\.com/doi/epdf/10\.',
         lambda m: m.group(0).replace('/doi/epdf/', '/doi/pdf/')),
        (r'^https?://(www\.)?ajronline\.org/doi/epdf/10\.',
         lambda m: m.group(0).replace('/doi/epdf/', '/doi/pdf/')),
        (r'^https?://(www\.)?pubs\.acs\.org/doi/epdf/10\.',
         lambda m: m.group(0).replace('/doi/epdf/', '/doi/pdf/')),
        (r'^https?://(www\.)?royalsocietypublishing\.org/doi/epdf/10\.',
         lambda m: m.group(0).replace('/doi/epdf/', '/doi/pdf/')),
        (r'^https?://(www\.)?onlinelibrary\.wiley\.com/doi/epdf/10\.',
         lambda m: m.group(0).replace('/epdf/', '/pdfdirect/')),
        (r'^https?://(journals\.)?healio\.com/doi/epdf/10\.',
         lambda m: m.group(0).replace('/doi/epdf/', '/doi/pdf/')),
        (r'^https?://(pubs\.)?rsna\.org/doi/epdf/10\.',
         lambda m: m.group(0).replace('/doi/epdf/', '/doi/pdf/')),
    ]

    for pattern, replacement in transformations:
        if callable(replacement):
            url = replacement(re.match(pattern, url))
        else:
            url = re.sub(pattern, replacement, url)

    # Handle Nature PDFs
    if url.startswith(
            'https://www.nature.com/articles/') and url.endswith(
            '.pdf'):
        reference_pdf = re.sub(r'\.pdf$', '_reference.pdf', url)
        if reference_pdf in html_str:
            return reference_pdf

    return url


# Hosts whose pages carry a licence statement that is not the article's own: a site-wide
# footer ("content of this site is licensed CC BY"), a DOI-independent shell page, a
# metadata aggregator, or a publisher whose licence text is known to be wrong. A licence
# scraped from these hosts is discarded; the registered (Crossref/feed) licence stands.
UNTRUSTED_LICENSE_HOSTS = (
    'indianjournalofmarketing.com',
    'rnajournal.cshlp.org',
    'press.umich.edu',
    'genome.cshlp.org',
    'medlit.ru',
    'journals.eco-vector.com',
    'alife-robotics.co.jp',
    'un-pub.eu',
    'zniso.fcgie.ru',
    'molbiolcell.org',
    'jcog.com.tr',
    'aimsciences.org',
    'soed.in',
    'berghahnjournals.com',
    'ojs.ual.es',
    'cjc-online.ca',
    # 2026-09-10: site-wide footer / shell-page licences on paywalled content
    'scientific.net',        # Trans Tech: footer "for open access content ... CC-BY" on every page
    'schwabeonline.ch',      # Schwabe: DOI-independent elibrary shell page with a CC BY badge
    'indianjournals.com',    # Diva: pages marked Paid parse as cc-by
    'crossref.org',          # defunct-DOI page and the multiple-resolution chooser (site licence CC BY)
    'doaj.org',              # DOAJ article pages carry the DOAJ site licence (CC BY-SA), not the article's
)


# Whole-site open-access publishers that state their licence once, in the site footer, for every article they serve,
# with no per-article statement and no licence in Crossref. On these hosts the footer IS the article's licence, so the
# footer rule in page_potential_license_text() does not apply (oxjob #1792, 14 Nov 2026: a re-parse under that rule
# dropped IJISRT's cc-by-nc from 10,764 pages and Juniper's cc-by from 4,469, turning gold and hybrid works bronze).
# Add a host only when every article on it is open under the footer's licence.
SITE_LICENSE_HOSTS = (
    'ijisrt.com',             # <footer>: "This work is licensed under a Creative Commons Attribution-NonCommercial 4.0 ..."
    'juniperpublishers.com',  # "Open Access by Juniper Publishers is licensed under a Creative Commons Attribution 4.0 ..."
    # #2239, round 3: the same rule, each host checked against its labelled pages (all agree) and the stored licences
    'doi.nilu.no',            # EBAS datasets: "EBAS data is licensed under CC BY 4.0" (the site: "All rights reserved")
    'clausiuspress.com',      # "All published work is licensed under a Creative Commons Attribution 4.0 International License."
    # OEBL biographies: "Text: Creative Commons BY-NC-SA 3.0 AT". Harvested from hw.oeaw.ac.at / epub.oeaw.ac.at with
    # no stored URL: the host then comes from the page's <meta name="DC.Identifier" content="https://www.biographien.ac.at">,
    # the first http-valued meta tag, which is the last resort of the callers' get_base_url_from_soup().
    'biographien.ac.at',
    # #2239, round 7 (charter § 6, 17 Nov 2026 08:20, rule 4): each host checked on its own
    'eve.gd',                 # a one-author blog (Rogue Scholar DOIs): "all material on this site is licensed under CC BY 4.0"
    'wals.info',              # "WALS Online ... is licensed under CC BY 4.0": the dataset, each record a page of it
)
# One more whole-site host is not on the list because its footer names a licence per year of publication:
# aclanthology.org, read by acl_anthology_license_text() (version_and_license.py).


def _url_host(url):
    return (urlparse(url).hostname or url.split('//')[-1].split('/')[0]).lower()


def _host_in(url, hosts):
    hostname = _url_host(url)
    return any(hostname == host or hostname.endswith('.' + host) for host in hosts)


# Parts of a whole-site host whose items are not the site's own work (#2239, round 7): wals.info's reference database
# (/refdb/record/<ref>, OAI set oai:refdb.wals.info) describes other authors' publications ("Redden et al. 1963"), which
# WALS's footer does not license; the charter's test (ee51803) is that the work is one of the items the footer licenses.
_SITE_LICENSE_EXCEPT = (('wals.info', '/refdb/'),)


def site_license_covers_articles(url):
    """True when the page's host licenses every article in its site footer (SITE_LICENSE_HOSTS)."""
    return bool(url) and _host_in(url, SITE_LICENSE_HOSTS) and not any(
        _host_in(url, (host,)) and part in (urlparse(url).path or '') for host, part in _SITE_LICENSE_EXCEPT)


def trust_publisher_license(url):
    if not url:
        return True  # Trust by default if no URL is provided

    hostname = _url_host(url)

    if _host_in(url, UNTRUSTED_LICENSE_HOSTS):
        return False

    if hostname.endswith('rupress.org'):
        # landing pages have license text like "available after 6 months under ..."
        # we don't need this for new articles because the licenses are in Crossref
        volume_no = re.findall(r'rupress\.org/jcb/[^/]+/(\d+)', url)
        try:
            if volume_no and int(volume_no[0]) < 217:
                # 217 is the first volume in 2018, before that we need the license text but the delay is now irrelevant
                return True
            else:
                # 2018 or later, ignore the license and get it from Crossref
                return False
        except ValueError:
            return False

    return True

def _transform_meta_pdf(link, page):
    if link and link.href:
        link.href = re.sub('(https?://[\w\.]*onlinelibrary.wiley.com/doi/)pdf(/.+)', r'\1pdfdirect\2', link.href)
        link.href = re.sub('(^https?://drops\.dagstuhl\.de/.*\.pdf)/$', r'\1', link.href)
        # https://repository.ubn.ru.nl/bitstream/2066/47467/1/47467.pdf ->
        # https://repository.ubn.ru.nl/bitstream/handle/2066/47467/1/47467.pdf
        link.href = re.sub(r'^(https?://repository\.ubn\.ru\.nl/bitstream/)(\d+.*\.pdf)$', r'\1handle/\2', link.href)
        link.href = re.sub(r'^http://(journal\.nileuniversity.edu\.ng/?.*)', r'https://\1', link.href)
        link.href = re.sub(r'^http://virginialibrariesjournal\.org//articles', r'http://virginialibrariesjournal.org/articles', link.href)
        link.href = re.sub(r'^http://www.(ecologyandsociety.org/.*.pdf)', r'https://www.\1', link.href)

        # preview PDF
        nature_pdf = re.match(r'^https?://www\.nature\.com(/articles/[a-z0-9-]*.pdf)', link.href)
        if nature_pdf:
            reference_pdf = re.sub(r'\.pdf$', '_reference.pdf',  nature_pdf.group(1))
            if reference_pdf in page:
                link.href = reference_pdf

    return link

# For repo landing page
def find_repo_version(page):
    if "accepted manuscript" in page:
        return "acceptedVersion"
    return "submittedVersion"


# bepress / Digital Commons pages name the PDF meta bepress_citation_pdf_url and often carry no plain citation_pdf_url
# (= https://pharesst.irsst.qc.ca/rapports-scientifique/175/, oxjob #937). The plain name wins when a page has both;
# either way the link's anchor is "<meta citation_pdf_url>", so the known-bad meta rules in is_known_bad_link apply.
_PDF_META_NAMES = ("citation_pdf_url", "bepress_citation_pdf_url")


_META_PDF = _sx.page_cache([])  # [page, content]: the meta tag's link read last, for a page str read again (the same object)


def _meta_pdf_in_head(page):
    """_meta_pdf_content(page, tree) without the whole page's tree, when the leading part of the page that
    head_elements() parses settles it: the first meta named citation_pdf_url with a content there, made with every
    meta before it as in the whole page, is the one the loop below takes first."""
    found = head_elements(page, b"citation_pdf_url", "//meta")
    if not found:
        return
    wanted = _PDF_META_NAMES[0]
    for meta, complete in found:
        if not complete:
            return
        if meta.attrib.get('name', None) == wanted or meta.attrib.get('property', None) == wanted:
            if "content" in meta.attrib:
                _META_PDF[:] = [page, meta.attrib["content"]]
                return


def _meta_pdf_content(page, tree):
    if _META_PDF and _META_PDF[0] is page:
        return _META_PDF[1]
    content = None
    metas = tree.xpath("//meta")
    for wanted in _PDF_META_NAMES:
        for meta in metas:
            meta_name = meta.attrib.get('name', None)
            meta_property = meta.attrib.get('property', None)

            if meta_name == wanted or meta_property == wanted:
                if "content" in meta.attrib:
                    content = meta.attrib["content"]
                    break
        if content is not None:
            break
    if isinstance(page, str):
        _META_PDF[:] = [page, content]
    return content


def get_pdf_in_meta(page):
    if "citation_pdf_url" in page:
        if not (_META_PDF and _META_PDF[0] is page) and not shared_tree_ready(page):
            _meta_pdf_in_head(page)
        tree = None if _META_PDF and _META_PDF[0] is page else shared_tree_and_source(page)[0]
        if tree is not None or _META_PDF and _META_PDF[0] is page:
            content = _meta_pdf_content(page, tree)
            if content is not None:
                link = DuckLink(href=content, anchor="<meta citation_pdf_url>")
                return _transform_meta_pdf(link, page)
        else:
            # backup if tree fails
            for wanted in _PDF_META_NAMES:
                regex = r'<meta name="{}" content="(.*?)">'.format(wanted)
                matches = re.findall(regex, page)
                if matches:
                    link = DuckLink(href=matches[0], anchor="<meta citation_pdf_url>")
                    return _transform_meta_pdf(link, page)
    return None


_CC_SHORTHAND_KEYS = {"ccbyncnd", "ccbyncsa", "ccbynd", "ccbysa", "ccbync", "ccby"}
_CC_SHORTHAND_RE = re.compile(
    r'(?<![a-z0-9])cc[\s\-]*by(?:[\s\-]*nc)?(?:[\s\-]*(?:nd|sa))?(?![a-z0-9])', re.IGNORECASE)


# The family name and the short form without "CC", in words: "Licencia Creative Commons BY-NC-ND 4.0", an article's own
# licence block (#2239, round 8: revistas.cef.udima.es). Read as "CC BY-NC-ND". Capitals and a space after the family
# name, two terms or more: "Creative Commons by ..." is also plain English, and a file name such as
# "creative-commons-by-nc-nd-300x104.png" is a picture, not words.
_CC_FAMILY_SHORT_FORM = re.compile(r"(?i:creative\s+commons)\s+(BY(?:[\s\-](?:NC|ND|SA)){1,2})\b")


_FUTURE_LICENSE = re.compile(r"may be licensed under [^.;]{0,80}? on publication", re.I)
# _CC_SHORTHAND_RE without the case flag and the edges, for lower-cased text: "c", "b" and "y" are matched by no
# other character than their two cases, and lower-casing changes no whitespace or "-"
_CC_SHORTHAND_GATE = re.compile(r'cc[\s\-]*by')
# ... in caseless_ascii_bytes(): a white-space character there is an ASCII one or bytes 0x80-0xFF
_CC_SHORTHAND_GATE_BYTES = re.compile(rb'cc[\x09-\x0d\x1c-\x20\x80-\xff\-]*by')
_LOOKUP_GATES = ("creativecommons", "arxiv.org")


def _gate_of(lookup):
    for gate in _LOOKUP_GATES:
        if lookup.startswith(gate):
            return gate
    return None


def _cc_shorthand_matches(text):
    """_CC_SHORTHAND_RE.finditer(text), the matches in order. Each starts at a "cc" in either case (only "c" and "C"
    match "c" in it), and none starts inside another (in a match, "c" is the second letter of "cc" or follows "n", and
    a match starts with no letter or digit before it): the pattern matched at each such place, in order."""
    places = set()
    for pair in ("cc", "cC", "Cc", "CC"):
        at = text.find(pair)
        while at >= 0:
            places.add(at)
            at = text.find(pair, at + 1)
    match = _CC_SHORTHAND_RE.match
    return [m for m in (match(text, at) for at in sorted(places)) if m is not None]


def _places(text, needle):
    """Where needle starts in text, in order ([] when nowhere); True when that is in many places."""
    places = []
    at = text.find(needle)
    while at >= 0:
        if len(places) >= 64:
            return True
        places.append(at)
        at = text.find(needle, at + 1)
    return places


def find_normalized_license(text, is_dataset=False):
    if not text:
        return None
    if 'ommons BY' in text:
        text = _CC_FAMILY_SHORT_FORM.sub(r"CC \1", text)
    # a licence the work may get later is not its licence (JMIR Preprints: "While the final peer-reviewed paper may be
    # licensed under a CC BY license on publication, at this stage authors and publisher expressly prohibit
    # redistribution of this draft paper")
    if 'may be licensed under' in text:
        text = _FUTURE_LICENSE.sub(" ", text)

    # "NonDerivative(s)" is "NoDerivatives": "Creative Commons Attribution-NonCommercial-NonDerivative 4.0" read as
    # cc-by-nc, the name cut short (#2239, round 6: an OJS journal's footer, revistas.ucr.ac.cr)
    lowered = caseless_ascii_bytes(text)
    if lowered is None:
        normalized_text = text.replace(" ", "").replace("-", "").lower().replace("nonderiv", "noderiv")
        key = str
    else:  # (the same ASCII, in UTF-8: lower-casing maps no character to a space, "-" or other ASCII than an ASCII
        # letter's, and every lookup is ASCII)
        normalized_text = lowered.replace(b" ", b"").replace(b"-", b"").replace(b"nonderiv", b"noderiv")
        key = ascii_bytes

    # the lookup order matters
    # assumes no spaces, no dashes, and all lowercase
    # inspired by https://github.com/CottageLabs/blackbox/blob/fc13e5855bd13137cf1ef8f5e93883234fdab464/service/licences.py
    # thanks CottageLabs!  :)

    license_lookups = [
        ("koreanjpathol.org/authors/access.php", "cc-by-nc"),  # their access page says it is all cc-by-nc now
        ("elsevier.com/openaccess/userlicense", "publisher-specific-oa"),  #remove the - because is removed in normalized_text above
        ("pubs.acs.org/page/policy/authorchoice_termsofuse.html", "publisher-specific-oa"),
        # ACS's article header badge: <a href="/page/policy/authorchoice_termsofuse.html">ACS AuthorChoice</a>
        ("/page/policy/authorchoice_termsofuse.html", "publisher-specific-oa"),
        ("open.canada.ca/en/opengovernmentlicencecanada", "other-oa"),

        ("creativecommons.org/licenses/byncnd", "cc-by-nc-nd"),
        ("creativecommonsattributionnoncommercialnoderiv", "cc-by-nc-nd"),
        ("ccbyncnd", "cc-by-nc-nd"),

        ("creativecommons.org/licenses/byncsa", "cc-by-nc-sa"),
        ("creativecommonsattributionnoncommercialsharealike", "cc-by-nc-sa"),
        ("ccbyncsa", "cc-by-nc-sa"),

        ("creativecommons.org/licenses/bynd", "cc-by-nd"),
        ("creativecommonsattributionnoderiv", "cc-by-nd"),
        ("ccbynd", "cc-by-nd"),

        ("creativecommons.org/licenses/bysa", "cc-by-sa"),
        ("creativecommonsattributionsharealike", "cc-by-sa"),
        ("ccbysa", "cc-by-sa"),

        ("creativecommons.org/licenses/bync", "cc-by-nc"),
        ("creativecommonsattributionnoncommercial", "cc-by-nc"),
        ("ccbync", "cc-by-nc"),

        ("creativecommons.org/licenses/by", "cc-by"),
        ("creativecommonsattribution", "cc-by"),
        ("ccby", "cc-by"),

        ("creativecommons.org/publicdomain/zero", "public-domain"),
        ("creativecommonszero", "public-domain"),

        ("creativecommons.org/publicdomain/mark", "public-domain"),
        ("publicdomain", "public-domain"),
        # the rights statement of digitised and extracted works (Plazi treatments, BHL scans): "No known copyright
        # restrictions apply." The label counts it as a public-domain statement (#2239, round 2: 2 of 2 dev pages)
        ("noknowncopyrightrestrictions", "public-domain"),

        ("arxiv.orgperpetual", "publisher-specific-oa"),
        ("arxiv.orgnonexclusive", "publisher-specific-oa"),
        # ... and the same licence as arXiv's abstract pages link it (div.abs-license), which the two keys above never
        # matched: "arxiv.org/licenses/nonexclusive-distrib/1.0/", or "assumed-1991-2003/" for 1991-2003 papers, the
        # non-exclusive licence arXiv assumes for them (#2239, round 8b: none on every such page of two draws)
        ("arxiv.org/licenses/nonexclusivedistrib", "publisher-specific-oa"),
        ("arxiv.org/licenses/assumed19912003", "publisher-specific-oa"),
    ]

    if is_dataset:
        license_lookups += [
            ("mit", "mit"),
            ("gpl3", "gpl-3"),
            ("gpl2", "gpl-2"),
            ("gpl", "gpl"),
            ("apache2", "apache-2.0"),
        ]

    # The bare "cc by[-nc][-nd|-sa]" shorthands must stand as tokens in the ORIGINAL text.
    # Matching them as substrings of the space/hyphen-stripped text let base64 blobs and
    # random identifiers license a page (indianjournals.com: "...sheep rearers..." encodes
    # to "...ccbyzwfy..." -> cc-by, 2026-09).
    shorthands = None  # (read when first asked for)
    # a lookup that starts with one of these is in the text only where it is: at one of its places
    gates = {gate: _places(normalized_text, key(gate)) for gate in _LOOKUP_GATES}

    for (lookup, license) in license_lookups:
        if lookup in _CC_SHORTHAND_KEYS:
            if shorthands is None:
                shorthands = set()
                if lowered is None or _CC_SHORTHAND_GATE_BYTES.search(lowered):  # (every match has one, lower-cased)
                    for m in _cc_shorthand_matches(text):
                        shorthands.add(re.sub(r'[\s\-]', '', m.group(0)).lower())
            if lookup in shorthands:
                return license
            continue
        gate = _gate_of(lookup)
        if gate is not None:
            places = gates[gate]
            if not places:
                continue
            if places is not True:
                needle = key(lookup)
                if not any(normalized_text.startswith(needle, place) for place in places):
                    continue
        if key(lookup) in normalized_text:
            if license == "public-domain":
                try:
                    if key("worksnotinthepublicdomain") in normalized_text:
                        return None
                except:
                    # some kind of unicode exception
                    return None
            return license
    return None



_QUOTED = re.compile(r"'[^']*'")
_NEEDLE = re.compile(r"[A-Za-z0-9 _-]+")
_FINDER_NEEDS = {}


def _finder_needs(finder):
    """What a page must have for the XPath `finder` to match anything in it: ("attr", name, s) a string s in the value
    of an attribute of that name, ("text", s) a string s in a text node, ("tag", name) an element of that name; None
    when it can't be read off."""
    needs = _FINDER_NEEDS.get(finder)
    if needs is None:
        needs = []
        bare = _QUOTED.sub("''", finder)
        if " or " in bare or " and " in bare or "not(" in bare or "|" in bare:
            needs = False  # (only positive conditions, all of them needed)
        else:
            for pattern in (r"@([\w-]+)\s*=\s*'([^']*)'", r"(?:contains|starts-with)\(@([\w-]+),\s*'([^']*)'\)"):
                needs.extend(("attr", name, value) for name, value in re.findall(pattern, finder))
            for pattern in (r"text\(\)\s*=\s*'([^']*)'", r"text\(\)\[contains\(\.,\s*'([^']*)'\)\]"):
                needs.extend(("text", value) for value in re.findall(pattern, finder))
            tag = re.fullmatch(r"//([a-z][a-z0-9-]*)", finder)
            if tag:
                needs.append(("tag", tag.group(1)))
            if not needs or not all(need[0] != "text" or _NEEDLE.fullmatch(need[1]) for need in needs):
                needs = False
        _FINDER_NEEDS[finder] = needs
    return needs


def _finder_may_match(finder, tree, absent):
    """False only when the XPath `finder` matches nothing in `tree`, as it is or with any parts cleared. `absent`:
    (strings no value of the attributes the finders test holds, strings not in the source) from _absent_needles()."""
    needs = _finder_needs(finder)
    if not needs:
        return True
    absent_in_values, absent_in_source = absent
    for need in needs:
        if need[0] == "tag":
            if next(tree.getroottree().iter(need[1]), None) is None:
                return False
        elif need[0] == "attr":
            if need[2] in absent_in_values:
                return False
        elif need[1] in absent_in_source:
            return False
    return True


_ATTRIBUTE_NEEDS = {}


def _finder_attribute_needs(finder):
    """The strings an attribute value must hold for the XPath `finder` to match anything (the attribute tests of
    _finder_needs); () when it can't be read off."""
    needs = _ATTRIBUTE_NEEDS.get(finder)
    if needs is None:
        bare = _QUOTED.sub("''", finder)
        needs = ()
        if not (" or " in bare or " and " in bare or "not(" in bare or "|" in bare):
            found = [value for pattern in (r"@[\w-]+\s*=\s*'([^']*)'", r"(?:contains|starts-with)\(@[\w-]+,\s*'([^']*)'\)")
                     for value in re.findall(pattern, finder)]
            if all(_NEEDLE.fullmatch(value) for value in found):
                needs = tuple(found)
        _ATTRIBUTE_NEEDS[finder] = needs
    return needs


def finder_attribute_absent(finder, source, absent):
    """True only when the XPath `finder` matches nothing in the tree get_tree_and_source() read from `source` (the
    tree as it is, with any parts cleared, or with elements that have no attributes added): a string it needs in an
    attribute value is not in the source. `absent`: the strings known not to be in the source (an ever-growing set).
    """
    for value in _finder_attribute_needs(finder):
        if value in absent:
            return True
        if not literal_in_source(source, value):
            absent.add(value)
            return True
    return False


_NEEDLE_PLANS = {}  # finders -> (attribute names, attribute needles, text needles shortest first)
_ATTRIBUTE_VALUES = {}  # attribute names -> the XPaths of all their values in a document, one per name


def _absent_needles(finders, tree, source):
    """(the strings the finders need in an attribute value that no value of those attributes in the tree holds, the
    strings they need in a text node that are not in the source, which may be None: then none), each read shortest
    first: a string that holds one known to be absent is absent too."""
    plan_key = tuple(finders)
    plan = _NEEDLE_PLANS.get(plan_key)
    if plan is None:
        names, in_values, in_source = set(), set(), set()
        for finder in finders:
            for need in _finder_needs(finder) or ():
                if need[0] == "attr":
                    names.add(need[1])
                    in_values.add(need[2])
                elif need[0] == "text":
                    in_source.add(need[1])
        plan = _NEEDLE_PLANS[plan_key] = (tuple(sorted(names)), tuple(in_values), tuple(sorted(in_source, key=len)))
    key, in_values, in_source = plan
    finders = _ATTRIBUTE_VALUES.get(key)
    if finders is None:
        finders = _ATTRIBUTE_VALUES[key] = [f"//@{name}" for name in key]
    # (a needle with no NUL in it lies within one value; one name at a time: a union is sorted in document order)
    values = "\0".join(["\0".join(tree.xpath(finder, smart_strings=False)) for finder in finders])
    absent_in_values = {needle for needle in in_values if needle not in values}
    absent_in_source = set()
    if source is not None:
        for needle in in_source:
            if any(known in needle for known in absent_in_source) or not literal_in_source(source, needle):
                absent_in_source.add(needle)
    return absent_in_values, absent_in_source


_USEFUL_LINKS = _sx.page_cache([])  # [page, its links]: the last str page read by get_useful_links()


# oxjob #3733: a reference list that only a heading marks. WordPress, Elementor, Wix and hand-made journal templates put
# the list in plain <p> / <ol> elements after a "References" line (<p><strong>References:</strong></p>, <span>, <h3>), with
# no container class the bad-section list could name, so a cited report's PDF became the article's PDF: Revista FT
# (777 works read bronze on one, Q4 accuracy check #3722), publish.fun (ZD 31211: arXiv preprints and an AAMAS paper),
# 1economic.ru's journals ("Источники:"), ecfor.ru ("Литература/References"), Revista sanitaria ("BIBLIOGRAFÍA"),
# AJMC ("REFERENCES"). The site-specific finders above (//p[text()='References']/following-sibling::p and its kin)
# were this rule for one host each. Words compared after lower-casing and trimming spaces and ":.-*" around them; a
# heading of two names joined by "/" (Литература/References) counts when both are listed.
_REFERENCE_HEADINGS = frozenset([
    # English
    'references', 'reference', 'reference list', 'list of references', 'references cited', 'cited references',
    'references and notes', 'notes and references', 'bibliography', 'select bibliography', 'selected bibliography',
    'literature', 'literature cited', 'cited literature', 'works cited', 'sources', 'sources and literature',
    'notes', 'endnotes', 'footnotes', 'bibliographic references',
    # Portuguese, Spanish, Catalan, Galician
    'referências', 'referências bibliográficas', 'referencias', 'referencias bibliográficas', 'referencias bibliograficas',
    'referências bibliograficas', 'bibliografia', 'bibliografía', 'bibliografía citada', 'literatura citada', 'fontes',
    'fuentes', 'notas', 'notas y referencias', 'lista de referências', 'lista de referencias', 'referències', 'referències bibliogràfiques',
    # French, Italian
    'références', 'références bibliographiques', 'bibliographie', 'riferimenti', 'riferimenti bibliografici',
    # German, Dutch, Nordic
    'literatur', 'literaturverzeichnis', 'quellen', 'quellenverzeichnis', 'quellen und literatur', 'anmerkungen',
    'referenzen', 'literatuur', 'literatuurlijst', 'litteratur', 'referenser', 'kilder', 'lähteet', 'kirjallisuus',
    # Slavic, Baltic, Hungarian, Romanian, Greek
    'литература', 'список литературы', 'источники', 'список источников', 'список использованных источников',
    'список использованной литературы', 'использованные источники', 'литература и источники', 'библиография',
    'библиографический список', 'примечания', 'література', 'список літератури', 'джерела', 'список джерел',
    'список використаних джерел', 'використані джерела', 'список використаної літератури', 'бібліографія',
    'piśmiennictwo', 'przypisy', 'źródła', 'literatura',
    'použitá literatura', 'seznam literatury', 'izvori', 'literatūra', 'šaltiniai', 'irodalom', 'felhasznált irodalom',
    'irodalomjegyzék', 'bibliografie', 'referințe', 'βιβλιογραφία', 'αναφορές',
    # Turkish, Indonesian, Malay, Vietnamese
    'kaynaklar', 'kaynakça', 'daftar pustaka', 'daftar rujukan', 'rujukan', 'referensi', 'tài liệu tham khảo',
    # Arabic, Persian, East Asian
    'المراجع', 'مراجع', 'المصادر', 'المصادر والمراجع', 'منابع', 'فهرست منابع', '参考文献', '参考資料', '参考资料',
    '引用文献', '참고문헌',
])
_HEADING_TAGS = frozenset(['h1', 'h2', 'h3', 'h4', 'h5', 'h6'])
# where a heading's words may sit; never a link (a "References" tab or menu entry), a list item, a cell or a control
_HEADING_TEXT_TAGS = _HEADING_TAGS | frozenset(['p', 'div', 'span', 'strong', 'b', 'em', 'i', 'u', 'font', 'dt',
                                                'header', 'summary', 'small', 'big'])
# a heading block never grows into one of these: the list lies inside the article, after the heading
_HEADING_STOP_TAGS = frozenset(['body', 'html', 'article', 'main', 'section', 'aside', 'nav', 'footer', 'form', 'li',
                                'ol', 'ul', 'table', 'td', 'th', 'a'])


def _heading_key(text):
    key = re.sub(r'\s+', ' ', unicodedata.normalize('NFC', text)).strip().lower()
    key = key.strip(' :.-–—*#[]()')
    # a section number before the word: "6 REFERÊNCIAS", "5. REFERÊNCIAS", "12. References", "VII. Bibliografia"
    key = re.sub(r'^(?:\d{1,2}(?:\.\d{1,2})*|[ivxlc]{1,6})\.?\s+', '', key)
    return key.strip(' :.-–—*#[]()')


def _is_reference_heading(text):
    key = _heading_key(text)
    if not key or len(key) > 60:
        return False
    if key in _REFERENCE_HEADINGS:
        return True
    parts = [_heading_key(p) for p in key.split('/')]
    return len(parts) > 1 and all(p in _REFERENCE_HEADINGS for p in parts)


_REFERENCE_MARK = 'data-oxjob3733-reference'  # set on the <a> elements under a reference-list heading


def _mark_headed_reference_lists(tree):
    """Mark the links that follow a reference-list heading, up to the next real heading (oxjob #3733).

    A heading is an element whose whole text is one of _REFERENCE_HEADINGS, in a heading-like tag and outside any link,
    list item, cell or menu. Its block (the largest ancestor with the same text: <p><strong>References</strong></p> ->
    the <p>) is followed by the list: every <a> in the block's later siblings is marked, until a sibling is (or holds)
    an <h1>-<h6>. Marked, not cleared: flat templates put the article's own "Download PDF" after the references
    (jeas.ruet.ac.bd, nasledie-journal.ru, fncbst.ru), so find_pdf_link drops a marked link only when it leads to
    another site than the page's (_offsite_reference_link)."""
    blocks = []
    for text in tree.xpath('//text()[string-length(normalize-space(.)) > 3 and string-length(normalize-space(.)) < 70]'):
        if not _is_reference_heading(text):
            continue
        el = text.getparent()
        if el is not None and text.is_tail:  # "<strong><a id="_Toc1">7.</a> REFERÊNCIAS</strong>": the words follow a child
            el = el.getparent()
        if el is None or not isinstance(el.tag, str) or el.tag.lower() not in _HEADING_TEXT_TAGS:
            continue
        if not _is_reference_heading(el.text_content()):
            continue
        if any(isinstance(a.tag, str) and a.tag.lower() in ('a', 'li', 'td', 'th', 'button', 'option', 'label', 'nav',
                                                              'script', 'style', 'title', 'select')
               for a in el.iterancestors()):
            continue
        key = _heading_key(el.text_content())
        block = el
        while True:
            parent = block.getparent()
            if parent is None or not isinstance(parent.tag, str) or parent.tag.lower() in _HEADING_STOP_TAGS:
                break
            if _heading_key(parent.text_content()) != key:
                break
            block = parent
        blocks.append(block)
    for block in blocks:
        for sibling in block.itersiblings():
            if not isinstance(sibling.tag, str):
                continue
            if sibling.tag.lower() in _HEADING_TAGS or sibling.xpath('.//h1|.//h2|.//h3|.//h4|.//h5|.//h6'):
                break
            for a in sibling.iter('a'):
                a.set(_REFERENCE_MARK, '1')


_RESOLVER_SITES = frozenset(['doi.org', 'handle.net', 'dx.doi.org', 'hdl.handle.net'])
_SECOND_LEVEL_LABELS = frozenset(['com', 'org', 'net', 'edu', 'gov', 'ac', 'co', 'or', 'go', 'ne', 'gob', 'nic', 'mil',
                                  'gv', 'res', 'in', 'nhs', 'sch'])


def _site(host):
    """The registrable part of a host, near enough: 'manage.nasledie-journal.ru' -> 'nasledie-journal.ru',
    'www.revistaft.com.br' -> 'revistaft.com.br'."""
    labels = (host or '').lower().strip('.').split('.')
    if len(labels) < 2:
        return host or None
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVEL_LABELS:
        return '.'.join(labels[-3:])
    return '.'.join(labels[-2:])


def _page_site(resolved_url, page):
    """The page's own site: its resolved URL's, or, when that is a DOI or handle resolver (the page was parsed under
    its doi.org address), its canonical link's or og:url's. None when unknown."""
    site = _site(urlparse(resolved_url or '').hostname)
    if site and site not in _RESOLVER_SITES:
        return site
    head = page[:300000] if isinstance(page, str) else ''
    for pattern in (r'<link[^>]+rel=["\']canonical["\'][^>]*>', r'<meta[^>]+property=["\']og:url["\'][^>]*>'):
        tag = re.search(pattern, head, re.I)
        url = tag and re.search(r'(?:href|content)=["\'](https?://[^"\']+)', tag.group(0), re.I)
        if url:
            site = _site(urlparse(url.group(1)).hostname)
            if site and site not in _RESOLVER_SITES:
                return site
    return None


def _offsite_reference_link(link, resolved_url, page_site):
    """A link under a reference-list heading that leads to another site than the page's (oxjob #3733)."""
    attrib = getattr(link, 'attrib', None)
    if not page_site or attrib is None or attrib.get(_REFERENCE_MARK) != '1':
        return False
    host = urlparse((getattr(link, 'href', None) or '').strip()).hostname
    # a relative link ("/files/article.pdf") is the page's own, whatever address it was parsed under
    return host is not None and _site(host) != page_site


def get_useful_links(page):
    """The page's links that may lead to its full text. A str page read again (the same object) gets the same list
    (its links are read, never changed, by the callers)."""
    if _USEFUL_LINKS and _USEFUL_LINKS[0] is page:
        return list(_USEFUL_LINKS[1])
    links = _read_useful_links(page)
    if isinstance(page, str):
        _USEFUL_LINKS[:] = [page, list(links)]
    return links


def _read_useful_links(page):
    links = []

    tree, source = own_tree_and_source(page)
    if tree is None:
        return []
    button_links = _pdf_links_from_buttons(tree)  # (read before any part of the tree is cleared)

    # remove related content sections

    bad_section_finders = [
        # references and related content sections

        "//div[@class=\'relatedItem\']",  #http://www.tandfonline.com/doi/abs/10.4161/auto.19496
        "//ol[@class=\'links-for-figure\']",  #http://www.tandfonline.com/doi/abs/10.4161/auto.19496
        "//div[@class=\'citedBySection\']",  #10.3171/jns.1966.25.4.0458
        "//div[@class=\'references\']",  #https://www.emeraldinsight.com/doi/full/10.1108/IJCCSM-04-2017-0089
        "//div[@class=\'moduletable\']",  # http://vestnik.mrsu.ru/index.php/en/articles2-en/80-19-1/671-10-15507-0236-2910-029-201901-1
        "//div[contains(@class, 'ref-list')]", #https://www.jpmph.org/journal/view.php?doi=10.3961/jpmph.16.069
        "//div[contains(@class, 'references')]", #https://venue.ep.liu.se/article/view/1498
        "//div[@id=\'supplementary-material\']", #https://www.jpmph.org/journal/view.php?doi=10.3961/jpmph.16.069
        "//div[@id=\'toc\']",  # https://www.elgaronline.com/view/edcoll/9781781004326/9781781004326.xml
        "//div[contains(@class, 'cta-guide-authors')]",  # https://www.journals.elsevier.com/physics-of-the-dark-universe/
        "//div[contains(@class, 'footer-publication')]",  # https://www.journals.elsevier.com/physics-of-the-dark-universe/
        "//d-appendix",  # https://distill.pub/2017/aia/
        "//dt-appendix",  # https://distill.pub/2016/handwriting/
        "//div[starts-with(@id, 'dt-cite')]",  # https://distill.pub/2017/momentum/
        "//ol[contains(@class, 'ref-item')]",  # http://www.cjcrcn.org/article/html_9778.html
        "//div[contains(@class, 'NLM_back')]",      # https://pubs.acs.org/doi/10.1021/acs.est.7b05624
        "//div[contains(@class, 'NLM_citation')]",  # https://pubs.acs.org/doi/10.1021/acs.est.7b05624
        "//div[@id=\'relatedcontent\']",            # https://pubs.acs.org/doi/10.1021/acs.est.7b05624
        "//div[@id=\'author-infos\']",  # https://www.tandfonline.com/doi/full/10.1080/01639374.2019.1670767
        "//ul[@id=\'book-metrics\']",   # https://link.springer.com/book/10.1007%2F978-3-319-63811-9
        "//section[@id=\'article_references\']",   # https://www.nejm.org/doi/10.1056/NEJMms1702111
        "//section[@id=\'SupplementaryMaterial\']",   # https://link.springer.com/article/10.1057%2Fs41267-018-0191-3
        "//div[@id=\'attach_additional_files\']",   # https://digitalcommons.georgiasouthern.edu/ij-sotl/vol5/iss2/14/
        "//span[contains(@class, 'fa-lock')]",  # https://www.dora.lib4ri.ch/eawag/islandora/object/eawag%3A15303
        "//ul[@id=\'reflist\']",  # https://elibrary.steiner-verlag.de/article/10.25162/sprib-2019-0002
        "//div[@class=\'listbibl\']",  # http://sk.sagepub.com/reference/the-sage-handbook-of-television-studies
        "//div[contains(@class, 'summation-section')]",  # https://www.tandfonline.com/eprint/EHX2T4QAGTIYVPK7MJBF/full?target=10.1080/20507828.2019.1614768
        "//ul[contains(@class, 'references')]",  # https://www.tandfonline.com/eprint/EHX2T4QAGTIYVPK7MJBF/full?target=10.1080/20507828.2019.1614768
        "//p[text()='References']/following-sibling::p", # http://researcherslinks.com/current-issues/Effect-of-Different-Temperatures-on-Colony/20/1/2208/html
        "//span[contains(@class, 'ref-lnk')]",  # https://www.tandfonline.com/doi/full/10.1080/19386389.2017.1285143
        "//div[@id=\'referenceContainer\']",  # https://www.jbe-platform.com/content/journals/10.1075/ld.00050.kra
        "//div[contains(@class, 'table-of-content')]",  # https://onlinelibrary.wiley.com/doi/book/10.1002/9781118897126
        "//img[contains(@src, 'supplementary_material')]/following-sibling::p", # https://pure.mpg.de/pubman/faces/ViewItemOverviewPage.jsp?itemId=item_2171702
        "//span[text()[contains(., 'Supplemental Material')]]/parent::td/parent::tr",  # https://authors.library.caltech.edu/56142/
        "//div[@id=\'utpPrimaryNav\']",  # https://utpjournals.press/doi/10.3138/jsp.51.4.10
        "//p[@class=\'bibentry\']",  # http://research.ucc.ie/scenario/2019/01/Voelker/12/de
        "//a[contains(@class, 'cover-out')]",  # https://doi.org/10.5152/dir.2019.18142
        "//div[@class=\'footnotes\']",  # https://mhealth.jmir.org/2020/4/e19359/
        "//div[contains(@class, 'foot_notes')]",  # https://books.openedition.org/pupo/43808 — footnotes cite third-party PDFs (oxjob #786)
        "//*[contains(@class, 'widget--buy')]",  # https://books.openedition.org/pupo/43808 — "ePub / PDF" buy button → 7switch store (oxjob #786)
        # reference / footnote containers that cite third-party PDFs (oxjob #786, same bug as OpenEdition on other templates)
        "//div[contains(@class, 'eletters-comment')]",  # https://www.science.org/doi/10.1126/science.add2734 — reader eLetters cite third-party PDFs
        "//ol[contains(@class, 'articlereference')]",  # https://www.annualreviews.org/content/journals/10.1146/annurev-polisci-040723-013245
        "//li[contains(@class, 'refbody')]",  # annualreviews.org reference bodies
        "//ol[contains(@class, 'references')]",  # https://journals.plos.org/plosone/article?id=10.1371/journal.pone.0316527 — WHO/UNAIDS reports cited in <ol class="references">
        "//section[@id=\'footnotes\']",  # https://dl.acm.org/doi/10.1145/3746132 — <section id="footnotes"> cites the UN report
        "//*[@role=\'doc-footnote\']",  # DPUB-ARIA footnote (dl.acm.org)
        "//*[@role=\'doc-endnotes\']",  # DPUB-ARIA endnotes
        "//*[@role=\'doc-bibliography\']",  # DPUB-ARIA bibliography (dl.acm.org <section id="bibliography">)
        "//div[contains(@class, 'csl-bib-body')]",  # citeproc / Zotero bibliography (oxjob #3733)
        "//div[contains(@class, 'csl-entry')]",  # pharmaceutical-journal.com article pages (oxjob #3733)
        "//*[contains(@class, 'abt-bibliography')]",  # WordPress Academic Blogger's Toolkit reference list (oxjob #3733)
        "//h2[text()='References']/following-sibling::ul",  # http://hdl.handle.net/2027/spo.17063888.0037.114
        "//section[@id=\'article-references\']",  # https://journals.lww.com/academicmedicine/Fulltext/2015/05000/Implicit_Bias_Against_Sexual_Minorities_in.8.aspx
        "//div[@class=\'refs\']",  # https://articles.math.cas.cz/10.21136/AM.2020.0344-19
        "//div[@class=\'citation-content\']",  # https://cdnsciencepub.com/doi/10.1139/cjz-2019-0247
        "//li[@class=\'refbiblio\']",  # https://www.erudit.org/fr/revues/documentation/2021-v67-n1-documentation05867/1075634ar/
        "//div[@class=\'Citation\']", # https://mijn.bsl.nl/seksualiteit-kinderwens-vruchtbaarheidsproblemen-en-vruchtbaarhe/16090564
        "//section[@id=\'ej-article-sam-container\']", # https://journals.lww.com/epidem/Fulltext/2014/09000/Elemental_Composition_of_Particulate_Matter_and.5.aspx
        "//h4[text()='References']/following-sibling::p",  # https://editions.lib.umn.edu/openrivers/article/mapping-potawatomi-presences/
        "//li[contains(@class, 'article-references')]",  # https://www.nejm.org/doi/10.1056/NEJMc2032052
        "//section[@id=\'supplementary-materials']", # https://www.science.org/doi/pdf/10.1126/science.aan5893
        "//td[text()='References']/following-sibling::td", # http://www.rudmet.ru/journal/2021/article/33922/?language=en
        "//article[@id=\'ej-article-view\']//div[contains(@class, 'ejp-fulltext-content')]//p[contains(@id, 'JCL-P')]",  # https://journals.lww.com/oncology-times/Fulltext/2020/11200/UpToDate.4.aspx
        "//span[contains(@class, 'ref-list')]//span[contains(@class, 'reference')]", #  https://www.degruyter.com/document/doi/10.1515/ijamh-2020-0111/html
        "//div[contains(@class, 'ncbiinpagenav')]",  # https://www.ncbi.nlm.nih.gov/pmc/articles/PMC6657953/
        "//h4[text()[contains(., 'Multimedia Appendix')]]/following-sibling::a",  # https://www.researchprotocols.org/2019/1/e11540/
        "//section[contains(@class, 'references')]",  # http://ojs.ual.es/ojs/index.php/eea/article/view/5974
        "//h3[text()='Acknowledgements']/following-sibling::p",  # https://www.tandfonline.com/doi/full/10.1080/02635143.2016.1248928
        "//div[@id=\'references-list\']",  # https://www.cambridge.org/core/books/abs/juries-lay-judges-and-mixed-courts/worldwide-perspective-on-lay-participation/E0CA7057A55D03C4500371752E352571
        "//h2[text()='Notes']/following-sibling::ol//p[@class=\'alinea\']", # https://www.erudit.org/fr/revues/im/2015-n26-im02640/1037312ar/
        "//h2[text()='Policies and information']/following-sibling::ul",  # https://www.emerald.com/insight/content/doi/10.1108/RSR-06-2021-0025/full/html

        # can't tell what chapter/section goes with what doi
        "//div[@id=\'booktoc\']",  # https://link.springer.com/book/10.1007%2F978-3-319-63811-9
        "//div[@id=\'tocWrapper\']",  # https://www.elgaronline.com/view/edcoll/9781786431417/9781786431417.xml
        "//tr[@class=\'bookTocEntryRow\']",  # https://www.degruyter.com/document/doi/10.3138/9781487514976/html
    ]

    absent = _absent_needles(bad_section_finders, tree, source)
    for section_finder in bad_section_finders:
        if not _finder_may_match(section_finder, tree, absent):
            continue  # (clearing never adds what a finder looks for)
        for bad_section in tree.xpath(section_finder):
            bad_section.clear()

    _mark_headed_reference_lists(tree)

    # now get the links
    link_elements = tree.xpath("//a")

    for link in link_elements:
        # NFC: a page may spell accents decomposed (e + U+0301, PhareSST's "Te&#769;le&#769;charger"), which never
        # equals the precomposed literals the anchor checks use ("télécharger"); oxjob #937
        link_text = unicodedata.normalize('NFC', link.text_content()).strip().lower()
        if link_text:
            link.anchor = link_text
            if "href" in link.attrib:
                link.href = link.attrib["href"]
        elif "data-tooltip" in link.attrib and 'download pdf' in link.attrib['data-tooltip'].lower():
            link.anchor = link.attrib['data-tooltip']
            if 'href' in link.attrib:
                link.href = link.attrib['href']
        elif 'title' in link.attrib and ('download fulltext' in link.attrib['title'].lower() or 'download pdf' in link.attrib['title'].lower()):
            link.anchor = 'title: {}'.format(link.attrib['title'])
            if 'href' in link.attrib:
                link.href = link.attrib['href']
        elif 'href' in link.attrib and '?create_pdf_query' in link.attrib['href'].lower():
            link.anchor = 'pdf_generator'
            link.href = link.attrib['href']
        else:
            # also a useful link if it has a solo image in it, and that image includes "pdf" in its filename
            link_content_elements = [l for l in link]
            if len(link_content_elements) == 1:
                link_insides = link_content_elements[0]
                if link_insides.tag == "img":
                    if "src" in link_insides.attrib and "pdf" in link_insides.attrib["src"]:
                        link.anchor = "image: {}".format(link_insides.attrib["src"])
                        if "href" in link.attrib:
                            link.href = link.attrib["href"]

        if hasattr(link, "anchor") and hasattr(link, "href"):
            links.append(link)

    # parent classes are used to find the pdf download links
    for link in link_elements:  # (tree.xpath("//a") again: nothing in the tree changed since)
        parent = link.getparent()  # ("./parent::*[1]/@class": the parent element's class, when it has one)
        parent_classes = (parent.get("class") or "").lower() if parent is not None else ""
        if "pdf-download" in parent_classes or "pdf-container" in parent_classes:
            links.append(DuckLink(href=link.attrib.get("href"), anchor=link.text_content()))

    links += button_links

    return links


def is_purchase_link(link):
    # = closed journal http://www.sciencedirect.com/science/article/pii/S0147651300920050
    if "purchase" in link.anchor:
        return True
    return False


# A link to an image, archive, data or media file is never the PDF (#2239 round 6: J-STAGE preview thumbnails, Zenodo
# figures, InvenioRDM's zip of every file); checked on the path, so "figure.png?download=1" counts.
NOT_PDF_FILE = re.compile(r"\.(?:jpe?g|png|gif|tiff?|bmp|svg|webp|zip|gz|tgz|tar|rar|7z|csv|tsv|xlsx?|mp4|mov|avi|mp3|"
                          r"wav|json|torrent|epub|mobi)$", re.I)


def is_not_pdf_file(url):
    try:
        parsed = urlparse(url or "")
    except ValueError:
        return False
    # archive.org's "ZIP of all files" link has no extension (http://archive.org/compress/02168_202012)
    return bool(NOT_PDF_FILE.search(parsed.path)) or (
        parsed.netloc.endswith("archive.org") and parsed.path.startswith("/compress/"))


_HREF_WORDS_LOWERED = []  # [white list, black list] of has_bad_href_word(), lower-cased


def has_bad_href_word(href):
    if is_not_pdf_file(href):  # skip to the next candidate link, not to no PDF at all
        return True
    href_blacklist = [
        # = closed 10.1021/acs.jafc.6b02480
        # editorial and advisory board
        "/eab/",

        # = closed 10.1021/acs.jafc.6b02480
        "/suppl_file/",

        # https://lirias.kuleuven.be/handle/123456789/372010
        "supplementary+file",

        # http://www.jstor.org/action/showSubscriptions
        "showsubscriptions",

        # 10.7763/ijiet.2014.v4.396
        "/faq",

        # 10.1515/fabl.1988.29.1.21
        "{{",

        # 10.2174/1389450116666150126111055
        "cdt-flyer",

        # 10.1111/fpa.12048
        "figures",

        # https://www.crossref.org/iPage?doi=10.3138%2Fecf.22.1.1
        "price-lists",

        # https://aaltodoc.aalto.fi/handle/123456789/30772
        "aaltodoc_pdf_a.pdf",

        # prescribing information, see http://www.nejm.org/doi/ref/10.1056/NEJMoa1509388#t=references
        "janssenmd.com",

        # prescribing information, see http://www.nejm.org/doi/ref/10.1056/NEJMoa1509388#t=references
        "community-register",

        # prescribing information, see http://www.nejm.org/doi/ref/10.1056/NEJMoa1509388#t=references
        "quickreference",

        # 10.4158/ep.14.4.458
        "libraryrequestform",

        # http://www.nature.com/nutd/journal/v6/n7/full/nutd201620a.html
        "iporeport",

        #https://ora.ox.ac.uk/objects/uuid:06829078-f55c-4b8e-8a34-f60489041e2a
        "no_local_copy",

        ".zip",

        # InvenioRDM's "Download all" button: a zip of every file in the record (https://zenodo.org/records/5807860)
        "/files-archive",

        # https://zenodo.org/record/1238858
        ".gz",

        # https://zenodo.org/record/1238858
        ".tar.",

        # http://www.bioone.org/doi/full/10.1642/AUK-18-8.1
        "/doi/full/10.1642",

        # dating site :(  10.1137/S0036142902418680 http://citeseerx.ist.psu.edu/viewdoc/summary?doi=10.1.1.144.7627
        "hyke.org",

        # is a citation http://orbit.dtu.dk/en/publications/autonomous-multisensor-microsystem-for-measurement-of-ocean-water-salinity(1dea807b-c309-40fd-a623-b6c28999f74f).html
        "&rendering=",

        ".fmatter",

        "/samples/",

        # http://ira.lib.polyu.edu.hk/handle/10397/78907
        "letter_to_publisher",

        # https://www.sciencedirect.com/science/article/abs/pii/S1428226796700911?via%3Dihub
        'first-page',

        # https://www.mitpressjournals.org/doi/abs/10.1162/evco_a_00219
        'lib_rec_form',

        # http://www.eurekaselect.com/107875/chapter/climate-change-and-snow-cover-in-the-european-alp
        'ebook-flyer',

        # http://digital.csic.es/handle/10261/134122
        'accesoRestringido',

        # https://www.springer.com/statistics/journal/11222
        '/productFlyer/',

        # https://touroscholar.touro.edu/nymc_fac_pubs/622/
        '/author_agreement',

        # a site's policy documents, a journal's author guidelines: never the work (the DOI Foundation's home page
        # links its trademark policy)
        'trademark-policy',
        # PANGAEA's tab-separated data download; APA's signed open-practices form among a supplement's files
        '?format=textfile',
        'open-practices-disclosure-form',
        # Scientific.Net's site navigation "Downloads" page (catalogues, forms)
        '/DocuCenter',
        'oapolicy.pdf',
        'Guidelines%20for%20Author',
        'Guidelines_for_Author',

        # a site's sign-in page behind a paid document's "Download" button, a repository's "Top downloads" list, an
        # app store teaser: pages, never the work's file
        '/login.html',
        'topdownloads.html',
        'download-the-app',

        # http://orca.cf.ac.uk/115888/
        'supinfo.pdf',

        # http://orca.cf.ac.uk/619/
        '/Appendix',

        # https://digitalcommons.fairfield.edu/business-facultypubs/31/
        'content_policy.pdf',

        # http://cds.cern.ch/record/1338672
        'BookTOC.pdf',
        'BookBackMatter.pdf',

        # https://www.goodfellowpublishers.com/academic-publishing.php?content=doi&doi=10.23912/9781911396512-3599
        'publishers-catalogue',

        # https://orbi.uliege.be/handle/2268/212705
        "_toc_",

        # https://pubs.usgs.gov/of/2004/1004/
        "adobe.com/products/acrobat",

        # https://physics.aps.org/articles/v13/31
        "featured-article-pdf",

        # http://www.jstor.org.libezproxy.open.ac.uk/stable/1446650
        "modern-slavery-act-statement.pdf",

        # https://pearl.plymouth.ac.uk/handle/10026.1/15597
        "Deposit_Agreement",

        # https://www.e-elgar.com/shop/gbp/the-elgar-companion-to-social-economics-second-edition-9781783478538.html
        '/product_flyer/',

        # https://journals.lww.com/jbjsjournal/FullText/2020/05200/Better_Late_Than_Never,_but_Is_Early_Best__.15.aspx
        'links.lww.com/JBJS/F791',

        # https://ctr.utpjournals.press/doi/10.3138/ctr.171.005
        'ctr_media_kit',
        'ctr_advertising_rates',

        # https://www.taylorfrancis.com/books/9780429465307
        'format=googlePreviewPdf',
        'type=googlepdf',

        # https://doaj.org/article/09fd431c6c99432490d9c4dfbfb2be98
        'guide_authors',

        # http://cds.cern.ch/record/898845/files/
        '_TOC.pdf',
        '_BookBackMatter.pdf',
        '_BookTOC.pdf',

        # https://www.econometricsociety.org/publications/econometrica/2019/05/01/distributional-framework-matched-employer-employee-data
        '-supplement.pdf',

        # https://www.thebhs.org/publications/the-herpetological-journal/volume-29-number-3-july-2019/1935-06-observations-of-threatened-asian-box-turtles-i-cuora-i-spp-on-trade-in-vietnam
        'ethicspolicy.pdf',

        # https://journals.lww.com/annalsofsurgery/Abstract/9000/Frailty_in_Older_Patients_Undergoing_Emergency.95070.aspx
        'coi_disclosure.pdf',

        # https://doi.org/10.1504/ijbge.2020.10028180
        '_leaflet.pdf',

        # https://search.mandumah.com/Record/1037229
        'User-manual.pdf',

        # https://dspace.stir.ac.uk/handle/1893/27593
        'table_final.pdf',

        # https://www.jmcp.org/doi/full/10.18553/jmcp.2019.25.7.817
        '/doi/full/10.18553/jmcp.',

        # http://repository.bilkent.edu.tr/handle/11693/75891
        'Bilkent-research-paper.pdf',

        # http://repositorio.conicyt.cl/handle/10533/172208
        'guia_busquedas_avanzadas.pdf',

        # https://journals.physiology.org/doi/abs/10.1152/ajplegacy.1910.26.6.413
        'PDFs/2017-Legacy-1516816496183.pdf',

        # https://opendocs.ids.ac.uk/opendocs/handle/20.500.12413/14067
        'TermsOfUse.pdf',

        # https://www.techscience.com/cmc/v70n3/44999
        'javascript:void',

        # https://www.nowpublishers.com/article/Details/FIN-015
        '/DownloadSummary/',

        # https://repositorio.unesp.br/handle/11449/161850
        'WOS000382116900027.pdf',
    ]

    href_whitelist = [
        # https://zenodo.org/record/3831263
        '190317_MainText_Figures_JNNP.pdf',
        # https://archive.nyu.edu/handle/2451/34777?mode=full
        'Using%20Google%20Forms%20to%20Track%20Library%20Space%20Usage%20w%20figures.pdf',
    ]
    href_whitelist_patterns = [
        # Wiley book front-matter landing pages expose the article PDF via
        # citation_pdf_url and /doi/pdf/10.1002/...fmatter anchors. The global
        # ".fmatter" blacklist is meant to avoid unrelated book front matter,
        # not to suppress a DOI-scoped Wiley PDF for the current row.
        r'(?:^|onlinelibrary\.wiley\.com)/doi/(?:pdfdirect|pdf|epdf)/10\.1002/[^?#\s"\'<>]+\.fmatter(?:[?#].*)?$',
        # TaylorFrancis book pages expose DOI-scoped PDF downloads through the
        # api.taylorfrancis.com content endpoint. The global "type=googlepdf"
        # blacklist suppresses catalog previews; keep the real DOI download.
        r'^https?://api\.taylorfrancis\.com/content/books/[^?#]+/download\?'
        r'(?=[^#]*\bidentifierName=doi\b)'
        r'(?=[^#]*\bidentifierValue=10\.)'
        r'(?=[^#]*\btype=googlepdf\b).*$',
    ]

    lowered = href.lower()
    if not _HREF_WORDS_LOWERED:  # (the lists above, lower-cased once)
        _HREF_WORDS_LOWERED.extend(
            (tuple(word.lower() for word in href_whitelist), tuple(word.lower() for word in href_blacklist)))
    words = _HREF_WORDS_LOWERED
    for good_word in words[0]:
        if good_word in lowered:
            return False

    for good_pattern in href_whitelist_patterns:
        if re.search(good_pattern, href, re.IGNORECASE):
            return False

    for bad_word in words[1]:
        if bad_word in lowered:
            return True

    bad_patterns = [
        r'jmir_v[a-z0-9]+_app\d+\.pdf',  # https://www.jmir.org/2019/9/e15011
        # A usage-statistics route shows how often the file was downloaded; it is not the file (#2239):
        # https://repository.hkust.edu.hk/ir/usage-metrics/download/1783.1-136951, anchor "Full-text downloads".
        # Only a path part named so: a file called "...non-linear metrics contribution.pdf" is still a file.
        r'/(?:usage|downloads?)[-_]?(?:metrics|statistics|stats)(?:[/?#]|$)',
        # A National Academies study's project page lists "Download all bios" (the committee members' biographies,
        # an 8-page dompdf file) before the report's own "Download PDF"; 160 NAP reports served the bios file as
        # their PDF (oxjob #1152, ZD 28305, 10.17226/28582 via projects/HMD-FNB-23-06/publication/28582).
        r'nationalacademies\.org/projects/[^/?#]+/download-bios(?:[/?#]|$)',
    ]

    for bad_pattern in bad_patterns:
        if re.findall(bad_pattern, href, re.IGNORECASE):
            return True

    return False


_ANCHOR_WORDS_LOWERED = []  # has_bad_anchor_word()'s list, lower-cased


def has_bad_anchor_word(anchor_text):
    anchor_blacklist = [
        # = closed repo https://works.bepress.com/ethan_white/27/
        "user",
        "guide",

        # = closed 10.1038/ncb3399
        "checklist",

        # wrong link
        "abstracts",

        # http://orbit.dtu.dk/en/publications/autonomous-multisensor-microsystem-for-measurement-of-ocean-water-salinity(1dea807b-c309-40fd-a623-b6c28999f74f).html
        "downloaded publications",

        # https://hal.archives-ouvertes.fr/hal-00085700
        "metadata from the pdf file",
        "récupérer les métadonnées à partir d'un fichier pdf",

        # = closed http://europepmc.org/abstract/med/18998885
        "bulk downloads",

        # http://www.utpjournals.press/doi/pdf/10.3138/utq.35.1.47
        "license agreement",

        # = closed 10.1021/acs.jafc.6b02480
        "masthead",

        # closed http://eprints.soton.ac.uk/342694/
        "download statistics",

        # a journal menu's ranking page, e-cmh.org article pages, 10.3350/cmh.2024.0252 (oxjob #3733)
        "most downloaded",

        # no examples for these yet
        "supplement",
        "figure",
        "faq",

        # https://www.biodiversitylibrary.org/bibliography/829
        "download MODS",
        "BibTeX citations",
        "RIS citations",

        'ACS ActiveView PDF',

        # https://doi.org/10.11607/jomi.4336
        'Submission Form',

        # https://doi.org/10.1117/3.651915
        'Sample Pages',

        # https://babel.hathitrust.org/cgi/pt?id=uc1.e0000431916&view=1up&seq=24
        'Download this page',
        'Download left page',
        'Download right page',

        # https://touroscholar.touro.edu/nymc_fac_pubs/622/
        'author agreement',

        # https://www.longwoods.com/content/25849
        'map to our office',

        # https://www.e-elgar.com/shop/the-art-of-mooting
        'download flyer',

        # https://www.nowpublishers.com/article/Details/ENT-062
        'download extract',

        # https://utpjournals.press/doi/full/10.3138/jsp.48.3.137
        'Call for Papers',

        # https://brill.com/view/title/14711
        'View PDF Flyer',

        # https://doi.org/10.17582/journal.pjz/20190204150214
        'Full Text HTML',

        # https://openresearch-repository.anu.edu.au/password-login
        'Submitting an item to the Open Research repository',

        # https://www.wageningenacademic.com/doi/10.3920/BM2020.0057
        'Download our catalogue',

        # https://onlinelibrary.wiley.com/toc/15213994/1877/89/22
        'Reprint Order Form',
        'Cost Confirmation and Order Form',
    ]
    if not _ANCHOR_WORDS_LOWERED:  # (the list above, lower-cased once)
        _ANCHOR_WORDS_LOWERED.extend(word.lower() for word in anchor_blacklist)
    lowered = anchor_text.lower()
    for bad_word in _ANCHOR_WORDS_LOWERED:
        if bad_word in lowered:
            return True

    return False


def is_known_bad_link(resolved_url, link: DuckLink):
    if re.search(r'^https?://repositorio\.uchile\.cl/handle', resolved_url):
        # these are abstracts
        return re.search(r'item_\d+\.pdf', link.href or '')

    if re.search(r'^https?://dial\.uclouvain\.be', resolved_url):
        # disclaimer parameter is an unstable key
        return re.search(r'downloader\.php\?.*disclaimer=', link.href or '')

    if re.search(r'^https?://(?:www)?\.goodfellowpublishers\.com', resolved_url):
        return re.search(r'free_files/', link.href or '', re.IGNORECASE)

    if re.search(r'^https?://(?:www)?\.intellectbooks\.com', resolved_url):
        return re.search(r'_nfc', link.href or '', re.IGNORECASE)

    if re.search(r'^https?://philpapers.org/rec/FISBAI', resolved_url):
        return link.href and link.href.endswith('FISBAI.pdf')

    if re.search(r'^https?://eresearch\.qmu\.ac\.uk/', resolved_url):
        return link.href and 'appendix.pdf' in link.href

    bad_meta_pdf_links = [
        r'^https?://cora\.ucc\.ie/bitstream/',
        # https://cora.ucc.ie/handle/10468/3838
        r'^https?://zefq-journal\.com/',
        # https://zefq-journal.com/article/S1865-9217(09)00200-1/pdf
        r'^https?://www\.nowpublishers\.com/',
        # https://www.nowpublishers.com/article/Details/ENT-062
        r'^https://dsa\.fullsight\.org/api/v1/'
    ]

    if link.anchor == '<meta citation_pdf_url>':
        for url_pattern in bad_meta_pdf_links:
            if re.search(url_pattern, link.href or ''):
                return True

    bad_meta_pdf_sites = [
        # https://researchonline.federation.edu.au/vital/access/manager/Repository/vital:11142
        r'^https?://researchonline\.federation\.edu\.au/vital/access/manager/Repository/',
        r'^https?://www.dora.lib4ri.ch/[^/]*/islandora/object/',
        r'^https?://ifs\.org\.uk/publications/',
        # https://ifs.org.uk/publications/14795
        r'^https?://ogma\.newcastle\.edu\.au',
        # https://nova.newcastle.edu.au/vital/access/manager/Repository/uon:6800/ATTACHMENT01
        r'^https?://cjon\.ons\.org',
        # https://cjon.ons.org/file/laursenaugust2020cjonpdf/download
        r'^https?://nowpublishers\.com',
        # https://nowpublishers.com/article/Details/ENT-085-2
        r'^https?://dspace\.library\.uu\.nl',
        # a better link with no redirect is in the page body
    ]

    if link.anchor == '<meta citation_pdf_url>':
        for url_pattern in bad_meta_pdf_sites:
            if re.search(url_pattern, resolved_url or ''):
                return True

    if link.href == 'https://dsq-sds.org/article/download/298/345':
        return True

    return False

def get_pdf_from_javascript(page):
    patterns = [
        r'"pdfUrl":"(.*?)"',
        r'"exportPdfDownloadUrl": ?"(.*?)"',
        r'"downloadPdfUrl":"(.*?)"',
        r'"fullTextPdfUrl":"(.*?)"'
    ]
    matches = []
    for pattern in patterns:
        if isinstance(page, str) and pattern[:pattern.index(":")] not in page:
            continue  # (each match starts with the quoted key)
        matches += re.findall(pattern, page)
    if matches:
        return DuckLink(href=decode_escaped_href(matches[0]), anchor="JavaScript PDF")
    return None


def find_sciencedirect_pdf_link(resolved_url, soup, page_with_scripts=None, page=None):
    """
    Find PDF link specifically for ScienceDirect pages
    """
    if "sciencedirect.com" not in resolved_url:
        return None

    # First check for the ViewPDF link in the accessbar
    pdf_links = _sx.select(soup, '.ViewPDF a')
    if pdf_links:
        href = pdf_links[0].get('href')
        # If href is directly available
        if href and href.startswith('http'):
            return DuckLink(href=href, anchor="View PDF")

    # If no direct link, construct the PDF URL from page metadata
    page_str = str(soup) if page is None else page  # `page`: str(soup), when the caller has it

    # Extract the pii value (article identifier)
    pii_match = re.search(r'<meta\s+content="([^"]+)"\s+name="citation_pii"', page_str)
    if not pii_match:
        pii_match = re.search(r'"pii":"([^"]+)"', page_str)

    if pii_match:
        pii = pii_match.group(1)

        # For ScienceDirect, we can construct the PDF URL with a standard pattern
        # The format is typically:
        # https://www.sciencedirect.com/science/article/pii/{PII}/pdfft?md5={MD5_HASH}&pid={PID}

        # First, try to find these values in the page
        md5_match = re.search(r'"md5":"([^"]+)"', page_str)
        pid_match = re.search(r'"pid":"([^"]+)"', page_str)

        if md5_match and pid_match:
            md5 = md5_match.group(1)
            pid = pid_match.group(1)
            pdf_url = f"https://www.sciencedirect.com/science/article/pii/{pii}/pdfft?md5={md5}&pid={pid}"
            return DuckLink(href=pdf_url, anchor="ScienceDirect PDF")
        else:
            # If we can't find the md5 and pid, we can still construct a URL that will redirect
            # This may not work for all articles but is worth trying
            pdf_url = f"https://www.sciencedirect.com/science/article/pii/{pii}/pdf"
            return DuckLink(href=pdf_url, anchor="ScienceDirect PDF")

    # Look for PDF links with specific patterns in the URL
    pdf_url_pattern = re.search(
        r'(https://www\.sciencedirect\.com/science/article/pii/[A-Za-z0-9]+/pdf(?:ft)?(?:\?[^"\'&\s]+)?)', page_str)
    if pdf_url_pattern:
        return DuckLink(href=pdf_url_pattern.group(1), anchor="ScienceDirect PDF")

    return None


# sui generis Verlag (suigeneris-verlag.ch, DOIs 10.38107/NNN): every book page carries the whole catalogue, one
# div.book_content.content_slug_<NNN> block per book, each with its own "OA-PDF laden" link (a.download_oa). Only
# the page's div.detail_page_buecher data-book attribute names the page's own book; its og:url is the home page, so
# a doi.org address sniffs to that. The finder took the first PDF on the page, the newest book's (oa_pdf-080 for
# every book), and stored parses held another book's PDF (056, 060, 067 -> 078; 015 -> 025; 041 -> 071). A book page
# gives only its own book's link, or none. Oxjob #937.
def is_suigeneris_page(resolved_url, soup):
    og_url = _sx.find(soup, 'meta', attrs={'property': 'og:url'})
    hosts = [urlparse(resolved_url or '').hostname or '',
             urlparse(og_url.get('content', '') if og_url else '').hostname or '']
    return any(h.lower().endswith('suigeneris-verlag.ch') for h in hosts)


def find_suigeneris_book_pdf_link(resolved_url, soup):
    """(True, the page's own book's OA-PDF link or None) for a sui generis book page; (False, None) otherwise."""
    page = _sx.find(soup, 'div', class_='detail_page_buecher', attrs={'data-book': True})
    if page is None or not is_suigeneris_page(resolved_url, soup):
        return False, None
    book = (page.get('data-book') or '').strip()
    block = _sx.find(soup, 'div', class_=f'content_slug_{book}') if book else None
    link = _sx.find(block, 'a', class_='download_oa', href=True) if block is not None else None
    if link is None or not link['href'].strip():
        return True, None
    return True, DuckLink(href=link['href'].strip(), anchor='OA-PDF')


_DOI_PDF_HREF = re.compile(r"/doi/(?:pdf|epdf|pdfplus|epdfplus|pdfdirect|reader)/(10\.[^?#&\s]+)", re.I)


_PAGE_DOI_META = re.compile(r"^(?:citation_doi|dc\.identifier|prism\.doi)$", re.I)


def _page_dois(soup):
    """The work's DOI as the page's own meta tags give it (lowercased), for telling its links from other works'."""
    dois = set()
    for meta in _sx.find_all(soup, "meta", attrs={"name": _PAGE_DOI_META}):
        content = (meta.get("content") or "").strip()
        m = re.search(r"(10\.\d{4,9}/\S+)$", content)
        if m:
            dois.add(m.group(1).lower().rstrip("/"))
    for meta in _sx.find_all(soup, "meta", attrs={"property": "og:url"}):
        m = re.search(r"/doi/(?:abs/|full/)?(10\.\d{4,9}/[^?#\s]+)", meta.get("content") or "")
        if m:
            dois.add(unquote(m.group(1)).lower().rstrip("/"))
    return dois


def _doi_pdf(link):
    """The DOI in a /doi/pdf/<DOI>-style reader link's href (lowercased), or None."""
    m = _DOI_PDF_HREF.search(link.href or "")
    return unquote(m.group(1)).lower().rstrip("/") if m else None


def _is_pdf_shaped(l) -> bool:
    h = (l.href or "").lower()
    return any(
        t in h
        for t in ("/pdf", "/epdf", "pdfft", ".pdf", "downloadpdf")
    )


def _is_pdf_candidate(link, resolved_url, soup, marks=None):
    """Whether find_pdf_link takes the link, when it gets to it. `marks`: a dict kept over one find_pdf_link call
    for what the soup says (the same for every link: nothing here changes the soup)."""
    if marks is None:
        marks = {}

    if is_known_bad_link(resolved_url, link):
        return False

    if is_purchase_link(link):
        return False

    # there are some links that are SURELY NOT the pdf for this article
    if has_bad_anchor_word(link.anchor):
        return False

    # there are some links that are SURELY NOT the pdf for this article
    if has_bad_href_word(link.href):
        return False

    # don't include links with newlines
    if link.href and "\n" in link.href and not any(s in link.href for s in [
        'securityanddefence.pl'
    ]):
        return False

    if link.href.startswith('#'):
        return False

    # "." is the page's own directory, a placeholder for a script's download (SPIE's "DOWNLOAD NOW" button)
    if link.href.strip() in ('.', './'):
        return False

    # download link ANCHOR text is something like "manuscript.pdf" or like "PDF (1 MB)"
    # = open repo http://hdl.handle.net/1893/372
    # = open repo https://research-repository.st-andrews.ac.uk/handle/10023/7421
    # = open repo http://dro.dur.ac.uk/1241/
    if link.anchor and "pdf" in link.anchor.lower():
        # handle https://utpjournals.press/doi/full/10.3138/tjt-2021-0016
        if (
            _utp_page(soup, marks)
            and "epdf" in link.href
        ):
            return False
        else:
            return True

    # button says download
    # = open repo https://works.bepress.com/ethan_white/45/
    # = open repo http://ro.uow.edu.au/aiimpapers/269/
    # = open repo http://eprints.whiterose.ac.uk/77866/
    if "download" in link.anchor or "télécharger" in link.anchor:
        if "citation" in link.anchor:
            pass
        else:
            return True

    # DSpace 7 bitstream download links
    # = open repo https://openrepository.aut.ac.nz/items/3d5db77d-22ff-44b4-b460-6b5949e958a7
    if link.href and "/bitstreams/" in link.href and link.href.rstrip("/").endswith("/download"):
        return True

    # want it to match for this one https://doi.org/10.2298/SGS0603181L
    # but not this one: 10.1097/00003643-201406001-00238
    plain = marks.get("plain")
    if plain is None:
        plain = marks["plain"] = bool(
            not _sx.find(soup, 'meta', {'name': lambda x: x and 'wkhealth' in x})
            and not _utp_page(soup, marks))
    if plain:
        if link.anchor and "full text" in link.anchor.lower():
            return True

        # "article text"
        if link.anchor and 'текст статьи' in link.anchor.lower():
            return True

    # https://www.oclc.org/research/publications/2020/resource-discovery-twenty-first-century-library.html
    if (
        re.search(r'^https?://(www\.)?oclc\.org', resolved_url)
        and link.href and link.href.endswith('.pdf')
        and link.anchor and ('download' in link.anchor.lower() or 'read' in link.anchor.lower())
    ):
        return True

    # https://www.aida-itea.org/index.php/revista-itea/contenidos?idArt=911&lang=esp
    if "aida-itea.org" in resolved_url and "pdf" in link.href:
        return True

    # http://www.rudmet.ru/journal/2021/article/33922/?language=en
    if (
        re.search(r'^https?://(www\.)?rudmet\.ru/journal/', resolved_url)
        and link.href and re.search(r'^https?://(www\.)?rudmet\.net/media/articles/.*\.pdf$', link.href)
    ):
        return True

    # https://dspace.library.uu.nl/handle/1874/354530
    # https://dspace.library.uu.nl/handle/1874/383562
    if (
        re.search(r'^https?://dspace\.library\.uu\.nl/', resolved_url)
        and link.anchor and  'open access version via utrecht university repository' in link.anchor.lower()
    ):
        return True


    # download link is identified with an image
    for img in link.findall(".//img"):
        try:
            if "pdf" in img.attrib["src"].lower() or "pdf" in img.attrib["class"].lower():
                return True
        except KeyError:
            pass

    try:
        if "pdf" in link.attrib["title"].lower():
            return True
        if "download/pdf" in link.href:
            return True
    except KeyError:
        pass

    anchor = link.anchor or ''
    href = link.href or ''
    version_labels = ['submitted version', 'accepted version', 'published version']

    if (
        any(re.match(r'^{}(?:\s+\([0-9.,gmkb ]+\))?$'.format(label), anchor.lower()) for label in version_labels)
        and (href.lower().endswith('.pdf') or '.pdf?' in href.lower())
    ):
        return True
    return False


def _utp_page(soup, marks):
    from parseland_lib.publisher.parsers.utp import UniversityOfTorontoPress
    utp = marks.get("utp")
    if utp is None:
        utp = marks["utp"] = bool(UniversityOfTorontoPress(soup).is_publisher_specific_parser())
    return utp


def find_pdf_link(resolved_url, soup, page_with_scripts=None, page=None) -> DuckLink:
    from parseland_lib.publisher.parsers.utp import UniversityOfTorontoPress
    # before looking in links, look in meta for the pdf link
    # = open journal http://onlinelibrary.wiley.com/doi/10.1111/j.1461-0248.2011.01645.x/abstract
    # = open journal http://doi.org/10.1002/meet.2011.14504801327
    # = open repo http://hdl.handle.net/10088/17542
    # = open http://handle.unsw.edu.au/1959.4/unsworks_38708 cc-by

    # logger.info(page)
    if page is None:  # `page`: str(soup), when the caller has it
        page = _sx.markup(soup)

    if "sciencedirect.com" in resolved_url:
        sd_link = find_sciencedirect_pdf_link(resolved_url, soup, page_with_scripts, page=page)
        if sd_link:
            return sd_link

    is_sg_book_page, sg_link = find_suigeneris_book_pdf_link(resolved_url, soup)
    if is_sg_book_page:
        return sg_link

    marks = {}  # (for _is_pdf_candidate)
    head = [get_pdf_in_meta(page), get_pdf_from_javascript(page_with_scripts or page)]
    first = next((link for link in head if link is not None), None)
    own_dois = None
    if first is not None and _is_pdf_shaped(first):
        # the first link read is the first one tried (a citation_pdf_url link, or a PDF-shaped one, goes first): when
        # it is the PDF, the page's other links are not read
        own_dois = _page_dois(soup)
        if (not own_dois or _doi_pdf(first) in (None, *own_dois)) and _is_pdf_candidate(first, resolved_url, soup, marks):
            return first
    links = head + get_useful_links(page)
    links = [link for link in links if link is not None]
    # oxjob #3733: a cited work's file in a reference list that only a heading marks ("References:", "Источники")
    page_site = _page_site(resolved_url, page)
    links = [link for link in links if not _offsite_reference_link(link, resolved_url, page_site)]

    # Prioritize PDF-shaped candidates before applying the 50-link safety cap.
    # On busy publisher pages (e.g. www.jacc.org, www.auajournals.org), the
    # actual PDF anchor sits past 50+ navigation / sidebar / related-articles
    # links — the unsorted cap was silently clipping them. Sorting PDF-shaped
    # links to the front keeps the 50-cap as a hard upper bound while ensuring
    # every plausible PDF link is evaluated.
    # The citation_pdf_url meta link is the page's own claim: it stays first
    # even when its href is not PDF-shaped (OJS ".../article/download/82/106").
    meta_first = [l for l in links[:1] if l.anchor == "<meta citation_pdf_url>" and (l.href or "").strip()]
    rest = links[len(meta_first):]
    pdf_shaped = [l for l in rest if _is_pdf_shaped(l)]
    others = [l for l in rest if not _is_pdf_shaped(l)]
    links = (meta_first + pdf_shaped + others)
    # an Atypon page lists other works' reader links ("Cited by", "Recommended": /doi/epdf/<their DOI>) beside the
    # work's own /doi/pdf/<DOI>: when the page names its DOI, another DOI's reader link is never the work's
    if own_dois is None:
        own_dois = _page_dois(soup)
    if own_dois:
        links = [l for l in links if _doi_pdf(l) is None or _doi_pdf(l) in own_dois]
    links = links[:50]  # limit to 50 links

    for link in links:
        if _is_pdf_candidate(link, resolved_url, soup, marks):
            return link

    return None


def get_link_target(url, base_url, strip_jsessionid=True):
    if strip_jsessionid:
        url = strip_jsessionid_from_url(url)
    # "www.example.org/files/x.pdf": an address without its scheme, not a path under the page's
    if url and re.match(r"www\.[a-z0-9-]+\.[a-z]", url, re.I):
        url = "https://" + url
    if base_url:
        url = urljoin(base_url, url)
        # a server-rendered app's own address left in its links ("http://localhost:4000/bitstreams/..."): the page's
        base = urlparse(base_url)
        if base.netloc and not re.match(r"(?:localhost|127\.0\.0\.1)(?::\d+)?$", base.netloc) and \
                re.match(r"https?://(?:localhost|127\.0\.0\.1)(?::\d+)?/", url or ""):
            url = re.sub(r"^https?://[^/]+", f"{base.scheme}://{base.netloc}", url)
    # "https://example.org/../files/x.pdf": a parent step above the site root goes nowhere
    if url:
        url = re.sub(r"^(https?://[^/]+)(?:/\.\.)+(?=/)", r"\1", url)
    return url


def clean_pdf_url(pdf_url, pdf_download_link):
    replacements = [
        (r'https?://recyt\.fecyt\.es/index\.php/EPI/article/view/', '/article/view/', '/article/download/'),
        (r'https?://(www\.)?(mitpressjournals\.org|journals\.uchicago\.edu)/doi/full/10\.+', '/doi/full/', '/doi/pdf/'),
        (r'https?://(www\.)?ascopubs\.org/doi/full/10\.+', '/doi/full/', '/doi/pdfdirect/'),
        (r'https?://(www\.)?(ahajournals\.org|journals\.sagepub\.com)/doi/reader/10\..+', '/doi/reader/', '/doi/pdf/'),
        (r'https?://(www\.)?tandfonline\.com/doi/full/10\..+', '/doi/full/', '/doi/pdf/'),
        (r'https?://(www\.)?tandfonline\.com/doi/abs/10\..+', '/doi/abs/', '/doi/pdf/'),
        (r'https?://(www\.)?(tandfonline\.com|ajronline\.org|pubs\.acs\.org|royalsocietypublishing\.org)/doi/epdf/10\..+', '/doi/epdf/', '/doi/pdf/'),
        (r'https?://(www\.)?onlinelibrary\.wiley\.com/doi/epdf/10\..+', '/epdf/', '/pdfdirect/'),
        (r'https?://(journals\.)?healio\.com/doi/epdf/10\..+', '/doi/epdf/', '/doi/pdf/'),
        (r'https?://(pubs\.)?rsna\.org/doi/epdf/10\..+', '/doi/epdf/', '/doi/pdf/')
    ]

    for pattern, old, new in replacements:
        if re.match(pattern, pdf_url):
            pdf_url = pdf_url.replace(old, new)
            pdf_download_link.href = pdf_download_link.href.replace(old, new)
            break

    return pdf_url, pdf_download_link


def discard_pdf_url(pdf_url, landing_url):

    parsed_pdf_url = urlparse(pdf_url)

    # PDF URLs work but aren't stable
    if parsed_pdf_url.hostname and parsed_pdf_url.hostname.endswith('exlibrisgroup.com') \
            and parsed_pdf_url.query and 'Expires=' in parsed_pdf_url.query:
        return True

    # many papers on the same page
    if landing_url == 'https://www.swarthmore.edu/donna-jo-napoli/publications-available-download':
        return True

    return False

def get_pdf_links_from_buttons(page):
    tree = get_tree(page)
    return _pdf_links_from_buttons(tree)


def _pdf_links_from_buttons(tree):
    pdf_links = []
    if tree is not None:
        button_elements = tree.xpath("//button[@onclick]")
        for button in button_elements:
            onclick = button.attrib.get("onclick", "")
            match = re.search(r"(https?:\/\/[^\s'\"]+\.pdf)", onclick)
            if match:
                pdf_links.append(DuckLink(href=match.group(1), anchor="<button onclick>"))
    return pdf_links


def find_doc_download_link(page):
    for link in get_useful_links(page):
        href = link.href
        if type(href) is str and ".doc" not in href:
            anchor = getattr(link, "anchor", None)
            if type(anchor) is str and ".doc" not in anchor:
                continue  # (not one to take whatever the tests below say, and they raise nothing on str values)

        # there are some links that are FOR SURE not the download for this article
        if has_bad_href_word(link.href):
            continue

        if has_bad_anchor_word(link.anchor):
            continue

        # = open repo https://lirias.kuleuven.be/handle/123456789/372010
        if ".doc" in link.href or ".doc" in link.anchor:
            return link

    return None


def find_bhl_view_link(url, page_content):
    hostname = urlparse(url).hostname
    if not (hostname and hostname.endswith('biodiversitylibrary.org')):
        return None

    view_links = [link for link in get_useful_links(page_content) if link.anchor == 'view article']
    return view_links[0] if view_links else None


def try_pdf_link_as_doc(resolved_url):
    hostname = urlparse(resolved_url).hostname
    if not hostname:
        return False

    doc_hosts = [
        'paleorxiv.org',
        'osf.io',
    ]

    for host in doc_hosts:
        if hostname.endswith(host):
            return True

    return False

def trust_repo_license(resolved_url):
    hostname = urlparse(resolved_url).hostname
    if not hostname:
        return False

    trusted_hosts = [
        'babel.hathitrust.org',
        'quod.lib.umich.edu',
        'taju.uniarts.fi',
    ]

    for host in trusted_hosts:
        if hostname.endswith(host):
            return True

    return False
