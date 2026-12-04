import re
import unicodedata
from urllib.parse import urlparse, urljoin

from bs4.element import CData, Comment, Doctype, NavigableString, ProcessingInstruction, Tag
from lxml import etree

from parseland_lib.fast_soup import IndexedSoup
from parseland_lib.legacy_parse_utils.strings import decode_escaped_href, \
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

_META_WILEY_RE = re.compile(r'(https?://[\w\.]*onlinelibrary.wiley.com/doi/)pdf(/.+)')
_META_DAGSTUHL_RE = re.compile(r'(^https?://drops\.dagstuhl\.de/.*\.pdf)/$')
_META_UBN_RE = re.compile(r'^(https?://repository\.ubn\.ru\.nl/bitstream/)(\d+.*\.pdf)$')
_META_NILE_RE = re.compile(r'^http://(journal\.nileuniversity.edu\.ng/?.*)')
_META_VLJ_RE = re.compile(r'^http://virginialibrariesjournal\.org//articles')
_META_ECOL_RE = re.compile(r'^http://www.(ecologyandsociety.org/.*.pdf)')
_META_NATURE_RE = re.compile(r'^https?://www\.nature\.com(/articles/[a-z0-9-]*\.pdf)')


def _transform_meta_pdf(link, page, soup=None):
    if link and link.href:
        href = link.href
        if 'wiley' in href:
            href = _META_WILEY_RE.sub(r'\1pdfdirect\2', href)
        if 'dagstuhl' in href:
            href = _META_DAGSTUHL_RE.sub(r'\1', href)
        if 'ubn.ru.nl' in href:
            href = _META_UBN_RE.sub(r'\1handle/\2', href)
        if 'nileuniversity' in href:
            href = _META_NILE_RE.sub(r'https://\1', href)
        if 'virginialibrariesjournal' in href:
            href = _META_VLJ_RE.sub(r'http://virginialibrariesjournal.org/articles', href)
        if 'ecologyandsociety' in href:
            href = _META_ECOL_RE.sub(r'https://www.\1', href)

        # preview PDF
        if 'nature.com' in href:
            nature_pdf = _META_NATURE_RE.match(href)
            if nature_pdf:
                reference_pdf = nature_pdf.group(1)[:-4] + '_reference.pdf'
                if page is None and soup is not None:
                    if type(soup) is IndexedSoup and not soup.raw_might_contain(reference_pdf):
                        page = ''
                    else:
                        page = str(soup)
                if page and reference_pdf in page:
                    href = reference_pdf
        link.href = href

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


def get_pdf_in_meta(page, soup=None):
    if soup is not None:
        if page is not None and "citation_pdf_url" not in page:
            return None
        if type(soup) is IndexedSoup:
            idx = soup._get_index()
            c_by_tag = getattr(idx, "_c_by_tag", None)
            if c_by_tag is not None:
                c_metas = c_by_tag.get("meta", ())
                if not c_metas:
                    return None
                for wanted in _PDF_META_NAMES:
                    for cel in c_metas:
                        if cel.get("name") == wanted or cel.get("property") == wanted:
                            val = cel.get("content")
                            if val is not None:
                                link = DuckLink(href=val, anchor="<meta citation_pdf_url>")
                                return _transform_meta_pdf(link, page, soup=soup)
                return None
            metas = idx.by_tag.get("meta", ())
        else:
            metas = soup.find_all("meta")
        if not metas:
            return None
        for wanted in _PDF_META_NAMES:
            for meta in metas:
                attrs = meta.attrs
                meta_name = attrs.get('name')
                meta_property = attrs.get('property')
                if meta_name == wanted or meta_property == wanted:
                    if "content" in attrs:
                        val = attrs["content"]
                        if isinstance(val, list):
                            val = " ".join(val)
                        elif val is None:
                            val = ""
                        link = DuckLink(href=val, anchor="<meta citation_pdf_url>")
                        return _transform_meta_pdf(link, page, soup=soup)
        return None

    if page and "citation_pdf_url" in page:
        tree = get_tree(page)
        if tree is not None:
            metas = tree.xpath("//meta")
            for wanted in _PDF_META_NAMES:
                for meta in metas:
                    meta_name = meta.attrib.get('name', None)
                    meta_property = meta.attrib.get('property', None)

                    if meta_name == wanted or meta_property == wanted:
                        if "content" in meta.attrib:
                            link = DuckLink(href=meta.attrib["content"], anchor="<meta citation_pdf_url>")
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
_SPACE_DASH_RE = re.compile(r'[\s\-]')


# The family name and the short form without "CC", in words: "Licencia Creative Commons BY-NC-ND 4.0", an article's own
# licence block (#2239, round 8: revistas.cef.udima.es). Read as "CC BY-NC-ND". Capitals and a space after the family
# name, two terms or more: "Creative Commons by ..." is also plain English, and a file name such as
# "creative-commons-by-nc-nd-300x104.png" is a picture, not words.
_CC_FAMILY_SHORT_FORM = re.compile(r"(?i:creative\s+commons)\s+(BY(?:[\s\-](?:NC|ND|SA)){1,2})\b")

_BASE_LICENSE_LOOKUPS = (
    ("koreanjpathol.org/authors/access.php", "cc-by-nc"),  # their access page says it is all cc-by-nc now
    ("elsevier.com/openaccess/userlicense", "publisher-specific-oa"),  #remove the - because is removed in normalized_text above
    ("pubs.acs.org/page/policy/authorchoice_termsofuse.html", "publisher-specific-oa"),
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
)

_DATASET_LICENSE_LOOKUPS = _BASE_LICENSE_LOOKUPS + (
    ("mit", "mit"),
    ("gpl3", "gpl-3"),
    ("gpl2", "gpl-2"),
    ("gpl", "gpl"),
    ("apache2", "apache-2.0"),
)


def _tag_license_lookups(lookups):
    out = []
    for lookup, lic in lookups:
        if lookup in _CC_SHORTHAND_KEYS:
            kind = 1
        elif lookup.startswith("creativecommons"):
            kind = 2
        elif lookup.startswith("arxiv.org"):
            kind = 3
        else:
            kind = 0
        out.append((kind, lookup, lic))
    return tuple(out)


_BASE_LICENSE_LOOKUPS_TAGGED = _tag_license_lookups(_BASE_LICENSE_LOOKUPS)
_DATASET_LICENSE_LOOKUPS_TAGGED = _tag_license_lookups(_DATASET_LICENSE_LOOKUPS)

_TRANS_LOWER = bytes(range(256)).lower()
_BASE_LICENSE_LOOKUPS_BYTES = tuple((k, l.encode("ascii"), lic) for k, l, lic in _BASE_LICENSE_LOOKUPS_TAGGED)
_DATASET_LICENSE_LOOKUPS_BYTES = tuple((k, l.encode("ascii"), lic) for k, l, lic in _DATASET_LICENSE_LOOKUPS_TAGGED)
_CC_BYTES_WS_HINT = re.compile(rb'cc[\t\n\r\x0b\x0c\x80-\xff]+by')
_CC_WS_NEXT_RE = re.compile(rb'cc[\t\n\r\x0b\x0c\x80-\xff]')
_CC_BYTES_SHORTHAND_RE = re.compile(
    rb'cc[\t\n\r\x0b\x0c \-]*by(?:[\t\n\r\x0b\x0c \-]*nc)?(?:[\t\n\r\x0b\x0c \-]*(?:nd|sa))?(?![a-z0-9])'
)
_ASCII_ALNUM_BYTES = frozenset(b"abcdefghijklmnopqrstuvwxyz0123456789")
_LAST_LICENSE_RESULT = (None, False, None)


def _find_normalized_license_str(text, is_dataset):
    normalized_text = text.replace(" ", "").replace("-", "").lower()
    if "nonderiv" in normalized_text:
        normalized_text = normalized_text.replace("nonderiv", "noderiv")

    license_lookups = _DATASET_LICENSE_LOOKUPS_TAGGED if is_dataset else _BASE_LICENSE_LOOKUPS_TAGGED
    shorthands = None
    has_cc_full = None
    has_arxiv = None

    for kind, lookup, license in license_lookups:
        if kind == 1:
            if shorthands is None:
                if "cc" in normalized_text and "by" in normalized_text:
                    shorthands = {_SPACE_DASH_RE.sub('', m.group(0)).lower() for m in _CC_SHORTHAND_RE.finditer(text)}
                else:
                    shorthands = ()
            if lookup in shorthands:
                return license
            continue
        if kind == 2:
            if has_cc_full is None:
                has_cc_full = "creativecommons" in normalized_text
            if not has_cc_full:
                continue
        elif kind == 3:
            if has_arxiv is None:
                has_arxiv = "arxiv.org" in normalized_text
            if not has_arxiv:
                continue
        if lookup in normalized_text:
            if license == "public-domain":
                try:
                    if "worksnotinthepublicdomain" in normalized_text:
                        return None
                except Exception:
                    return None
            return license
    return None


_LAST_UTF8_CACHE = (None, None)
_LAST_UTF8_LOWER_CACHE = (None, None)
_LAST_UTF8_NORM_CACHE = (None, None)


def seed_utf8_cache(text, b_raw, b_norm=None):
    global _LAST_UTF8_CACHE, _LAST_UTF8_NORM_CACHE
    _LAST_UTF8_CACHE = (text, b_raw)
    if b_norm is not None:
        _LAST_UTF8_NORM_CACHE = (text, b_norm)


def encode_utf8_cached(text):
    global _LAST_UTF8_CACHE
    if text is _LAST_UTF8_CACHE[0]:
        return _LAST_UTF8_CACHE[1]
    try:
        b = text.encode("utf-8")
    except UnicodeEncodeError:
        return None
    _LAST_UTF8_CACHE = (text, b)
    return b


def encode_utf8_lower_cached(text):
    global _LAST_UTF8_LOWER_CACHE
    if text is _LAST_UTF8_LOWER_CACHE[0]:
        return _LAST_UTF8_LOWER_CACHE[1]
    b = encode_utf8_cached(text)
    if b is None:
        return None
    bl = b.translate(_TRANS_LOWER)
    _LAST_UTF8_LOWER_CACHE = (text, bl)
    return bl


def find_normalized_license(text, is_dataset=False):
    global _LAST_LICENSE_RESULT
    if not text:
        return None
    last_text, last_ds, last_res = _LAST_LICENSE_RESULT
    if text is last_text and is_dataset == last_ds:
        return last_res

    orig_text = text
    if 'ommons BY' in text:
        text = _CC_FAMILY_SHORT_FORM.sub(r"CC \1", text)

    # Only U+0130 and U+212A lowercase to ASCII characters; fall back to str path if present.
    if "\u0130" in text or "\u212a" in text:
        res = _find_normalized_license_str(text, is_dataset)
        _LAST_LICENSE_RESULT = (orig_text, is_dataset, res)
        return res

    b_raw = encode_utf8_cached(text)
    if b_raw is None:
        res = _find_normalized_license_str(text, is_dataset)
        _LAST_LICENSE_RESULT = (orig_text, is_dataset, res)
        return res

    if text is _LAST_UTF8_NORM_CACHE[0]:
        b_norm = _LAST_UTF8_NORM_CACHE[1]
    else:
        b_norm = b_raw.translate(_TRANS_LOWER, b" -")
    if b"nonderiv" in b_norm:
        b_norm = b_norm.replace(b"nonderiv", b"noderiv")

    license_lookups = _DATASET_LICENSE_LOOKUPS_BYTES if is_dataset else _BASE_LICENSE_LOOKUPS_BYTES
    shorthands = None
    has_cc_full = None
    has_arxiv = None
    res = None

    for kind, lookup, license in license_lookups:
        if kind == 1:
            if shorthands is None:
                has_ccby = b"ccby" in b_norm
                need_str_cc = False
                ws_found = False
                if (not has_ccby or not b_raw.isascii()) and b"by" in b_norm and _CC_WS_NEXT_RE.search(b_norm) is not None:
                    m_ws = _CC_BYTES_WS_HINT.search(b_norm)
                    if m_ws is not None:
                        ws_found = True
                        if any(b >= 0x80 for b in m_ws.group(0)):
                            need_str_cc = True
                if has_ccby or ws_found:
                    if not need_str_cc:
                        b_lower = encode_utf8_lower_cached(text)
                        n_b = len(b_lower)
                        alnum = _ASCII_ALNUM_BYTES
                        sh_set = set()
                        for m in _CC_BYTES_SHORTHAND_RE.finditer(b_lower):
                            s, e = m.start(), m.end()
                            if (s > 0 and b_lower[s - 1] >= 0x80) or (e < n_b and b_lower[e] >= 0x80):
                                need_str_cc = True
                                break
                            if s == 0 or b_lower[s - 1] not in alnum:
                                sh_set.add(m.group(0).translate(None, b" -\t\n\r\x0b\x0c"))
                        if not need_str_cc:
                            shorthands = sh_set
                    if need_str_cc:
                        shorthands = {
                            _SPACE_DASH_RE.sub('', m.group(0)).lower().encode("ascii")
                            for m in _CC_SHORTHAND_RE.finditer(text)
                        }
                else:
                    shorthands = ()
            if lookup in shorthands:
                res = license
                break
            continue
        if kind == 2:
            if has_cc_full is None:
                has_cc_full = b"creativecommons" in b_norm
            if not has_cc_full:
                continue
        elif kind == 3:
            if has_arxiv is None:
                has_arxiv = b"arxiv.org" in b_norm
            if not has_arxiv:
                continue
        if lookup in b_norm:
            if license == "public-domain":
                if b"worksnotinthepublicdomain" in b_norm:
                    res = None
                    break
            res = license
            break

    _LAST_LICENSE_RESULT = (orig_text, is_dataset, res)
    return res



_USEFUL_LINKS_BAD_SECTIONS = tuple(
    (marker, etree.XPath(expr))
    for marker, expr in (
        ("relatedItem", "//div[@class='relatedItem']"),
        ("links-for-figure", "//ol[@class='links-for-figure']"),
        ("citedBySection", "//div[@class='citedBySection']"),
        ("references", "//div[@class='references']"),
        ("moduletable", "//div[@class='moduletable']"),
        ("ref-list", "//div[contains(@class, 'ref-list')]"),
        ("references", "//div[contains(@class, 'references')]"),
        ("supplementary-material", "//div[@id='supplementary-material']"),
        ("toc", "//div[@id='toc']"),
        ("cta-guide-authors", "//div[contains(@class, 'cta-guide-authors')]"),
        ("footer-publication", "//div[contains(@class, 'footer-publication')]"),
        ("appendix", "//d-appendix"),
        ("appendix", "//dt-appendix"),
        ("dt-cite", "//div[starts-with(@id, 'dt-cite')]"),
        ("ref-item", "//ol[contains(@class, 'ref-item')]"),
        ("NLM_back", "//div[contains(@class, 'NLM_back')]"),
        ("NLM_citation", "//div[contains(@class, 'NLM_citation')]"),
        ("relatedcontent", "//div[@id='relatedcontent']"),
        ("author-infos", "//div[@id='author-infos']"),
        ("book-metrics", "//ul[@id='book-metrics']"),
        ("article_references", "//section[@id='article_references']"),
        ("SupplementaryMaterial", "//section[@id='SupplementaryMaterial']"),
        ("attach_additional_files", "//div[@id='attach_additional_files']"),
        ("fa-lock", "//span[contains(@class, 'fa-lock')]"),
        ("reflist", "//ul[@id='reflist']"),
        ("listbibl", "//div[@class='listbibl']"),
        ("summation-section", "//div[contains(@class, 'summation-section')]"),
        ("references", "//ul[contains(@class, 'references')]"),
        ("References", "//p[text()='References']/following-sibling::p"),
        ("ref-lnk", "//span[contains(@class, 'ref-lnk')]"),
        ("referenceContainer", "//div[@id='referenceContainer']"),
        ("table-of-content", "//div[contains(@class, 'table-of-content')]"),
        ("supplementary_material", "//img[contains(@src, 'supplementary_material')]/following-sibling::p"),
        ("Supplemental", "//span[text()[contains(., 'Supplemental Material')]]/parent::td/parent::tr"),
        ("utpPrimaryNav", "//div[@id='utpPrimaryNav']"),
        ("bibentry", "//p[@class='bibentry']"),
        ("cover-out", "//a[contains(@class, 'cover-out')]"),
        ("footnotes", "//div[@class='footnotes']"),
        ("foot_notes", "//div[contains(@class, 'foot_notes')]"),
        ("widget--buy", "//*[contains(@class, 'widget--buy')]"),
        ("eletters-comment", "//div[contains(@class, 'eletters-comment')]"),
        ("articlereference", "//ol[contains(@class, 'articlereference')]"),
        ("refbody", "//li[contains(@class, 'refbody')]"),
        ("references", "//ol[contains(@class, 'references')]"),
        ("footnotes", "//section[@id='footnotes']"),
        ("doc-footnote", "//*[@role='doc-footnote']"),
        ("doc-endnotes", "//*[@role='doc-endnotes']"),
        ("doc-bibliography", "//*[@role='doc-bibliography']"),
        ("References", "//h2[text()='References']/following-sibling::ul"),
        ("article-references", "//section[@id='article-references']"),
        ("refs", "//div[@class='refs']"),
        ("citation-content", "//div[@class='citation-content']"),
        ("refbiblio", "//li[@class='refbiblio']"),
        ("Citation", "//div[@class='Citation']"),
        ("ej-article-sam-container", "//section[@id='ej-article-sam-container']"),
        ("References", "//h4[text()='References']/following-sibling::p"),
        ("article-references", "//li[contains(@class, 'article-references')]"),
        ("supplementary-materials", "//section[@id='supplementary-materials']"),
        ("References", "//td[text()='References']/following-sibling::td"),
        ("ej-article-view", "//article[@id='ej-article-view']//div[contains(@class, 'ejp-fulltext-content')]//p[contains(@id, 'JCL-P')]"),
        ("ref-list", "//span[contains(@class, 'ref-list')]//span[contains(@class, 'reference')]"),
        ("ncbiinpagenav", "//div[contains(@class, 'ncbiinpagenav')]"),
        ("Multimedia", "//h4[text()[contains(., 'Multimedia Appendix')]]/following-sibling::a"),
        ("references", "//section[contains(@class, 'references')]"),
        ("Acknowledgements", "//h3[text()='Acknowledgements']/following-sibling::p"),
        ("references-list", "//div[@id='references-list']"),
        ("Notes", "//h2[text()='Notes']/following-sibling::ol//p[@class='alinea']"),
        ("Policies", "//h2[text()='Policies and information']/following-sibling::ul"),
        ("booktoc", "//div[@id='booktoc']"),
        ("tocWrapper", "//div[@id='tocWrapper']"),
        ("bookTocEntryRow", "//tr[@class='bookTocEntryRow']"),
    )
)
_ALL_A_XPATH = etree.XPath("//a")
_BUTTON_ONCLICK_XPATH = etree.XPath("//button[@onclick]")
_BUTTON_PDF_RE = re.compile(r"(https?:\/\/[^\s'\"]+\.pdf)")


_EXACT_ID_BAD = (
    ("div", "supplementary-material"),
    ("div", "toc"),
    ("div", "relatedcontent"),
    ("div", "author-infos"),
    ("ul", "book-metrics"),
    ("section", "article_references"),
    ("section", "SupplementaryMaterial"),
    ("div", "attach_additional_files"),
    ("ul", "reflist"),
    ("div", "referenceContainer"),
    ("div", "utpPrimaryNav"),
    ("section", "footnotes"),
    ("section", "article-references"),
    ("section", "ej-article-sam-container"),
    ("section", "supplementary-materials"),
    ("div", "references-list"),
    ("div", "booktoc"),
    ("div", "tocWrapper"),
)
_EXACT_CLASS_BAD = (
    ("div", "relatedItem"),
    ("ol", "links-for-figure"),
    ("div", "citedBySection"),
    ("div", "references"),
    ("div", "moduletable"),
    ("div", "listbibl"),
    ("p", "bibentry"),
    ("div", "footnotes"),
    ("div", "foot_notes"),
    ("ol", "articlereference"),
    ("div", "refs"),
    ("div", "citation-content"),
    ("li", "refbiblio"),
    ("div", "Citation"),
    ("tr", "bookTocEntryRow"),
)
_CONTAINS_CLASS_BAD = (
    ("div", "ref-list"),
    ("div", "references"),
    ("div", "cta-guide-authors"),
    ("div", "footer-publication"),
    ("ol", "ref-item"),
    ("div", "NLM_back"),
    ("div", "NLM_citation"),
    ("span", "fa-lock"),
    ("div", "summation-section"),
    ("ul", "references"),
    ("span", "ref-lnk"),
    ("div", "table-of-content"),
    ("a", "cover-out"),
    (None, "widget--buy"),
    ("div", "eletters-comment"),
    ("li", "refbody"),
    ("ol", "references"),
    ("li", "article-references"),
    ("div", "ncbiinpagenav"),
    ("section", "references"),
)
_ROLE_BAD = ("doc-footnote", "doc-endnotes", "doc-bibliography")
_SKIP_STR_TYPES = (Comment, ProcessingInstruction, Doctype)


def _tag_text_content(tag):
    contents = tag._ch
    if contents is None:
        contents = tag.contents
    if not contents:
        return ""
    if len(contents) == 1:
        c0 = contents[0]
        tc0 = type(c0)
        if tc0 is str:
            return c0
        if tc0 is NavigableString or tc0 is CData:
            return str(c0)
    parts = []
    stack = list(reversed(contents))
    _Tag = Tag
    _NavStr = NavigableString
    _str = str
    _skip = _SKIP_STR_TYPES
    while stack:
        n = stack.pop()
        tn = type(n)
        if tn is _str or tn is _NavStr:
            parts.append(n)
        elif tn is _Tag:
            sub = n._ch
            if sub is None:
                sub = n.contents
            if sub:
                stack.extend(reversed(sub))
        elif isinstance(n, _Tag):
            sub = n._ch
            if sub is None:
                sub = n.contents
            if sub:
                stack.extend(reversed(sub))
        elif isinstance(n, _NavStr) and not isinstance(n, _skip):
            parts.append(n)
    return "".join(parts)


def _tag_direct_texts(tag):
    out = []
    ch = tag._ch
    if ch is None:
        ch = tag.contents
    _str = str
    for c in ch:
        tc = type(c)
        if tc is _str or tc is NavigableString:
            out.append(c)
        elif isinstance(c, NavigableString) and not isinstance(c, _SKIP_STR_TYPES):
            out.append(c)
    return out


def _following_siblings(tag, req_name):
    sib = tag.next_sibling
    _Tag = Tag
    while sib is not None:
        if (type(sib) is _Tag or isinstance(sib, _Tag)) and sib.name == req_name:
            yield sib
        sib = sib.next_sibling


def _has_ancestor(tag, anc_name, anc_id=None, anc_class_sub=None):
    cur = tag.parent
    while cur is not None:
        if cur.name == anc_name:
            if anc_id is not None:
                if cur.attrs.get("id") == anc_id:
                    return True
            elif anc_class_sub is not None:
                cls = cur.attrs.get("class")
                if cls:
                    s = " ".join(cls) if type(cls) is list else str(cls)
                    if anc_class_sub in s:
                        return True
            else:
                return True
        cur = cur.parent
    return False


class _SoupImgProxy:
    __slots__ = ("attrib",)

    def __init__(self, tag):
        attrs = tag.attrs
        d = {}
        for k, v in attrs.items():
            if type(v) is str:
                d[k] = v
            elif type(v) is list:
                d[k] = " ".join(v)
            elif v is not None:
                d[k] = str(v)
        self.attrib = d


class _SoupLinkProxy:
    __slots__ = ("_tag", "anchor", "href", "_attrib")

    def __init__(self, tag, anchor, href):
        self._tag = tag
        self.anchor = anchor
        self.href = href
        self._attrib = None

    @property
    def attrib(self):
        a = self._attrib
        if a is None:
            attrs = self._tag.attrs
            a = {}
            for k, v in attrs.items():
                if type(v) is str:
                    a[k] = v
                elif type(v) is list:
                    a[k] = " ".join(v)
                elif v is not None:
                    a[k] = str(v)
            self._attrib = a
        return a

    def findall(self, path):
        if path == ".//img":
            contents = self._tag._ch
            if contents is None:
                contents = self._tag.contents
            if not contents or (len(contents) == 1 and (type(contents[0]) is str or type(contents[0]) is NavigableString)):
                return []
            out = []
            stack = list(reversed(contents))
            _Tag = Tag
            while stack:
                n = stack.pop()
                if type(n) is _Tag or isinstance(n, _Tag):
                    if n.name == "img":
                        out.append(_SoupImgProxy(n))
                    sub = n._ch
                    if sub is None:
                        sub = n.contents
                    if sub:
                        stack.extend(reversed(sub))
            return out
        return []


class _CLinkProxy:
    __slots__ = ("_el", "anchor", "href")

    def __init__(self, el, anchor, href):
        self._el = el
        self.anchor = anchor
        self.href = href

    @property
    def attrib(self):
        return self._el.attrib

    def findall(self, path):
        el = self._el
        if len(el) == 0:
            return ()
        return el.findall(path)


def _c_has_ancestor(el, anc_name, anc_id=None, anc_class_sub=None):
    cur = el.getparent()
    while cur is not None:
        if cur.tag == anc_name:
            if anc_id is not None:
                if cur.get("id") == anc_id:
                    return True
            elif anc_class_sub is not None:
                cls = cur.get("class")
                if cls and anc_class_sub in cls:
                    return True
            else:
                return True
        cur = cur.getparent()
    return False


def _c_direct_texts(el):
    t = el.text
    if len(el) == 0:
        return (t,) if t else ()
    out = [t] if t else []
    for c in el:
        tl = c.tail
        if tl:
            out.append(tl)
    return out


def _get_useful_links_from_c_soup(soup, idx):
    c_by_tag = idx._c_by_tag
    c_by_id = idx._c_by_id
    c_by_class = idx._c_by_class
    rb = soup.raw_bytes_if_safe() if soup._str_cache is None else None

    excluded = set()
    add_ex = excluded.add

    for tname, tid in _EXACT_ID_BAD:
        els = c_by_id.get(tid)
        if els:
            for el in els:
                if el.tag == tname:
                    add_ex(el)
    if c_by_id and "dt-cite" in idx.id_names_str:
        for kid, els in c_by_id.items():
            if kid.startswith("dt-cite"):
                for el in els:
                    if el.tag == "div":
                        add_ex(el)
    for tname, cls in _EXACT_CLASS_BAD:
        els = c_by_class.get(cls)
        if els:
            for el in els:
                if el.tag == tname:
                    c = el.get("class")
                    if c == cls or (c is not None and c.strip() == cls):
                        add_ex(el)
    all_cls_keys = idx.class_names_str if c_by_class else ""
    if all_cls_keys:
        for tname, sub in _CONTAINS_CLASS_BAD:
            if sub in all_cls_keys:
                for ck, els in c_by_class.items():
                    if sub in ck:
                        if tname is None:
                            for el in els:
                                add_ex(el)
                        else:
                            for el in els:
                                if el.tag == tname:
                                    add_ex(el)
    role_map = idx._get_c_by_attr_val("role")
    if role_map:
        for role in _ROLE_BAD:
            els = role_map.get(role)
            if els:
                for el in els:
                    add_ex(el)
    for tname in ("d-appendix", "dt-appendix"):
        els = c_by_tag.get(tname)
        if els:
            for el in els:
                add_ex(el)
    if "ej-article-view" in c_by_id and "JCL-P" in idx.id_names_str:
        for kid, els in c_by_id.items():
            if "JCL-P" in kid:
                for el in els:
                    if (
                        el.tag == "p"
                        and _c_has_ancestor(el, "div", anc_class_sub="ejp-fulltext-content")
                        and _c_has_ancestor(el, "article", anc_id="ej-article-view")
                    ):
                        add_ex(el)
    if all_cls_keys and "ref-list" in all_cls_keys and "reference" in all_cls_keys:
        for ck, els in c_by_class.items():
            if "reference" in ck:
                for el in els:
                    if el.tag == "span" and _c_has_ancestor(el, "span", anc_class_sub="ref-list"):
                        add_ex(el)
    p_els = c_by_tag.get("p", ())
    td_els = c_by_tag.get("td", ())
    if (len(p_els) + len(td_els)) >= 20:
        has_refs = rb is None or b"References" in rb
    else:
        has_refs = True
    if has_refs:
        for p in p_els:
            if (p.text == "References") if len(p) == 0 else (p.text == "References" or any(c.tail == "References" for c in p)):
                sib = p.getnext()
                while sib is not None:
                    if sib.tag == "p":
                        add_ex(sib)
                    sib = sib.getnext()
        for td in td_els:
            if (td.text == "References") if len(td) == 0 else (td.text == "References" or any(c.tail == "References" for c in td)):
                sib = td.getnext()
                while sib is not None:
                    if sib.tag == "td":
                        add_ex(sib)
                    sib = sib.getnext()
    for h2 in c_by_tag.get("h2", ()):
        txts = _c_direct_texts(h2)
        if txts:
            if "References" in txts:
                sib = h2.getnext()
                while sib is not None:
                    if sib.tag == "ul":
                        add_ex(sib)
                    sib = sib.getnext()
            if "Policies and information" in txts:
                sib = h2.getnext()
                while sib is not None:
                    if sib.tag == "ul":
                        add_ex(sib)
                    sib = sib.getnext()
            if "Notes" in txts:
                sib = h2.getnext()
                while sib is not None:
                    if sib.tag == "ol":
                        for p in sib.iter("p"):
                            c = p.get("class")
                            if c == "alinea" or (c is not None and c.strip() == "alinea"):
                                add_ex(p)
                    sib = sib.getnext()
    for h3 in c_by_tag.get("h3", ()):
        if "Acknowledgements" in _c_direct_texts(h3):
            sib = h3.getnext()
            while sib is not None:
                if sib.tag == "p":
                    add_ex(sib)
                sib = sib.getnext()
    for h4 in c_by_tag.get("h4", ()):
        txts = _c_direct_texts(h4)
        if txts:
            if "References" in txts:
                sib = h4.getnext()
                while sib is not None:
                    if sib.tag == "p":
                        add_ex(sib)
                    sib = sib.getnext()
            if any("Multimedia Appendix" in s for s in txts):
                sib = h4.getnext()
                while sib is not None:
                    if sib.tag == "a":
                        add_ex(sib)
                    sib = sib.getnext()
    for img in c_by_tag.get("img", ()):
        src = img.get("src")
        if src and "supplementary_material" in src:
            sib = img.getnext()
            while sib is not None:
                if sib.tag == "p":
                    add_ex(sib)
                sib = sib.getnext()
    span_els = c_by_tag.get("span", ())
    if span_els and (len(span_els) < 25 or rb is None or b"Supplemental Material" in rb):
        for sp in span_els:
            txts = _c_direct_texts(sp)
            if txts and any("Supplemental Material" in s for s in txts):
                p1 = sp.getparent()
                if p1 is not None and p1.tag == "td":
                    p2 = p1.getparent()
                    if p2 is not None and p2.tag == "tr":
                        add_ex(p2)

    a_els = c_by_tag.get("a", ())
    if excluded:
        kept_as = []
        kept_anc = set()
        for a in a_els:
            if a in excluded:
                continue
            cur = a.getparent()
            trail = []
            skip = False
            while cur is not None:
                if cur in excluded:
                    skip = True
                    break
                if cur in kept_anc:
                    break
                trail.append(cur)
                cur = cur.getparent()
            if skip:
                if trail:
                    excluded.update(trail)
            else:
                if trail:
                    kept_anc.update(trail)
                kept_as.append(a)
    else:
        kept_as = a_els

    links = []
    _str = str
    for a in kept_as:
        href = a.get("href")
        if href is None:
            continue
        if len(a) == 0:
            raw_text = a.text or ""
        else:
            raw_text = "".join(a.itertext())
        if raw_text and not raw_text.isascii():
            raw_text = unicodedata.normalize('NFC', raw_text)
        link_text = raw_text.strip().lower()
        anchor = None
        if link_text:
            anchor = link_text
        else:
            dt = a.get("data-tooltip")
            if dt is not None and "download pdf" in dt.lower():
                anchor = dt
            else:
                ti = a.get("title")
                if ti is not None and ("download fulltext" in ti.lower() or "download pdf" in ti.lower()):
                    anchor = "title: " + ti
                elif "?create_pdf_query" in href.lower():
                    anchor = "pdf_generator"
                else:
                    child_tags = [c for c in a if type(c.tag) is _str]
                    if len(child_tags) == 1 and child_tags[0].tag == "img":
                        src = child_tags[0].get("src")
                        if src is not None and "pdf" in src:
                            anchor = "image: " + src
        if anchor is not None:
            links.append(_CLinkProxy(a, anchor, href))

    if all_cls_keys:
        all_cls_lower = idx.class_names_lower
        if "pdf-download" in all_cls_lower or "pdf-container" in all_cls_lower:
            for a in kept_as:
                parent = a.getparent()
                if parent is not None:
                    pclass = parent.get("class")
                    if pclass:
                        pl = pclass.lower()
                        if "pdf-download" in pl or "pdf-container" in pl:
                            raw_t = (a.text or "") if len(a) == 0 else "".join(a.itertext())
                            links.append(DuckLink(href=a.get("href"), anchor=raw_t))

    for btn in c_by_tag.get("button", ()):
        onclick = btn.get("onclick")
        if onclick and ".pdf" in onclick:
            match = _BUTTON_PDF_RE.search(onclick)
            if match:
                links.append(DuckLink(href=match.group(1), anchor="<button onclick>"))

    return links


def _get_useful_links_from_soup(soup):
    idx = soup._get_index()
    if hasattr(idx, "_c_by_tag"):
        return _get_useful_links_from_c_soup(soup, idx)
    by_tag = idx.by_tag
    by_id = idx.by_id
    by_class = idx.by_class
    by_attr_val = idx.by_attr_val
    rb = soup.raw_bytes_if_safe() if soup._str_cache is None else None

    excluded = set()
    add_ex = excluded.add

    for tname, tid in _EXACT_ID_BAD:
        tags = by_id.get(tid)
        if tags:
            for t in tags:
                if t.name == tname:
                    add_ex(id(t))
    if by_id and "dt-cite" in idx.id_names_str:
        for kid in by_id:
            if kid.startswith("dt-cite"):
                for t in by_id[kid]:
                    if t.name == "div":
                        add_ex(id(t))
    for tname, cls in _EXACT_CLASS_BAD:
        tags = by_class.get(cls)
        if tags:
            for t in tags:
                if t.name == tname:
                    c = t.attrs.get("class")
                    if c == [cls] or c == cls:
                        add_ex(id(t))
    all_cls_keys = idx.class_names_str if by_class else ""
    if all_cls_keys:
        for tname, sub in _CONTAINS_CLASS_BAD:
            if sub in all_cls_keys:
                for ck in by_class:
                    if sub in ck:
                        if tname is None:
                            for t in by_class[ck]:
                                add_ex(id(t))
                        else:
                            for t in by_class[ck]:
                                if t.name == tname:
                                    add_ex(id(t))
    for role in _ROLE_BAD:
        tags = by_attr_val.get(("role", role))
        if tags:
            for t in tags:
                add_ex(id(t))
    for tname in ("d-appendix", "dt-appendix"):
        tags = by_tag.get(tname)
        if tags:
            for t in tags:
                add_ex(id(t))
    if "ej-article-view" in by_id and "JCL-P" in idx.id_names_str:
        for kid in by_id:
            if "JCL-P" in kid:
                for t in by_id[kid]:
                    if (
                        t.name == "p"
                        and _has_ancestor(t, "div", anc_class_sub="ejp-fulltext-content")
                        and _has_ancestor(t, "article", anc_id="ej-article-view")
                    ):
                        add_ex(id(t))
    if all_cls_keys and "ref-list" in all_cls_keys and "reference" in all_cls_keys:
        for ck in by_class:
            if "reference" in ck:
                for t in by_class[ck]:
                    if t.name == "span" and _has_ancestor(t, "span", anc_class_sub="ref-list"):
                        add_ex(id(t))
    p_tags = by_tag.get("p", ())
    td_tags = by_tag.get("td", ())
    if (len(p_tags) + len(td_tags)) >= 20:
        has_refs = rb is None or b"References" in rb
    else:
        has_refs = True
    if has_refs:
        for p in p_tags:
            if "References" in _tag_direct_texts(p):
                for sib in _following_siblings(p, "p"):
                    add_ex(id(sib))
        for td in td_tags:
            if "References" in _tag_direct_texts(td):
                for sib in _following_siblings(td, "td"):
                    add_ex(id(sib))
    for h2 in by_tag.get("h2", ()):
        txts = _tag_direct_texts(h2)
        if txts:
            if "References" in txts:
                for sib in _following_siblings(h2, "ul"):
                    add_ex(id(sib))
            if "Policies and information" in txts:
                for sib in _following_siblings(h2, "ul"):
                    add_ex(id(sib))
            if "Notes" in txts:
                for sib in _following_siblings(h2, "ol"):
                    for p in sib.find_all("p", {"class": "alinea"}):
                        c = p.attrs.get("class")
                        if c == ["alinea"] or c == "alinea":
                            add_ex(id(p))
    for h3 in by_tag.get("h3", ()):
        if "Acknowledgements" in _tag_direct_texts(h3):
            for sib in _following_siblings(h3, "p"):
                add_ex(id(sib))
    for h4 in by_tag.get("h4", ()):
        txts = _tag_direct_texts(h4)
        if txts:
            if "References" in txts:
                for sib in _following_siblings(h4, "p"):
                    add_ex(id(sib))
            if any("Multimedia Appendix" in s for s in txts):
                for sib in _following_siblings(h4, "a"):
                    add_ex(id(sib))
    for img in by_tag.get("img", ()):
        src = img.attrs.get("src")
        if src and "supplementary_material" in src:
            for sib in _following_siblings(img, "p"):
                add_ex(id(sib))
    span_tags = by_tag.get("span", ())
    if span_tags and (len(span_tags) < 25 or rb is None or b"Supplemental Material" in rb):
        for sp in span_tags:
            txts = _tag_direct_texts(sp)
            if txts and any("Supplemental Material" in s for s in txts):
                p1 = sp.parent
                if p1 is not None and p1.name == "td":
                    p2 = p1.parent
                    if p2 is not None and p2.name == "tr":
                        add_ex(id(p2))

    a_tags = by_tag.get("a", ())
    if excluded:
        kept_as = []
        for a in a_tags:
            if id(a) in excluded:
                continue
            cur = a.parent
            skip = False
            while cur is not None and cur is not soup:
                if id(cur) in excluded:
                    skip = True
                    break
                cur = cur.parent
            if not skip:
                kept_as.append(a)
    else:
        kept_as = a_tags

    links = []
    _Tag = Tag
    _str = str
    _NavStr = NavigableString
    for a in kept_as:
        attrs = a.attrs
        href = attrs.get("href")
        if href is None:
            continue
        a_ch = a._ch
        if a_ch is not None:
            n_ch = len(a_ch)
            if n_ch == 0:
                raw_text = ""
            elif n_ch == 1 and (type(a_ch[0]) is _str or type(a_ch[0]) is _NavStr):
                raw_text = a_ch[0]
            else:
                raw_text = _tag_text_content(a)
        else:
            raw_text = _tag_text_content(a)
        if raw_text and not raw_text.isascii():
            raw_text = unicodedata.normalize('NFC', raw_text)
        link_text = raw_text.strip().lower()
        anchor = None
        if link_text:
            anchor = link_text
        else:
            dt = attrs.get("data-tooltip")
            if dt is not None and "download pdf" in dt.lower():
                anchor = dt
            else:
                ti = attrs.get("title")
                if ti is not None and ("download fulltext" in ti.lower() or "download pdf" in ti.lower()):
                    anchor = "title: " + ti
                elif "?create_pdf_query" in href.lower():
                    anchor = "pdf_generator"
                else:
                    if a_ch is None:
                        a_ch = a.contents
                    child_tags = [c for c in a_ch if type(c) is _Tag or isinstance(c, _Tag)]
                    if len(child_tags) == 1 and child_tags[0].name == "img":
                        src = child_tags[0].attrs.get("src")
                        if src is not None and "pdf" in src:
                            anchor = "image: " + src
        if anchor is not None:
            links.append(_SoupLinkProxy(a, anchor, href))

    if all_cls_keys:
        all_cls_lower = idx.class_names_lower
        if "pdf-download" in all_cls_lower or "pdf-container" in all_cls_lower:
            for a in kept_as:
                parent = a.parent
                if parent is not None and parent is not soup:
                    pclass = parent.attrs.get("class")
                    if pclass:
                        pl = (" ".join(pclass) if type(pclass) is list else str(pclass)).lower()
                        if "pdf-download" in pl or "pdf-container" in pl:
                            links.append(DuckLink(href=a.attrs.get("href"), anchor=_tag_text_content(a)))

    for btn in by_tag.get("button", ()):
        onclick = btn.attrs.get("onclick")
        if onclick and ".pdf" in onclick:
            match = _BUTTON_PDF_RE.search(onclick)
            if match:
                links.append(DuckLink(href=match.group(1), anchor="<button onclick>"))

    return links


def get_useful_links(page, soup=None):
    if soup is not None and type(soup) is IndexedSoup and not soup.is_xml:
        return _get_useful_links_from_soup(soup)
    if type(page) is IndexedSoup and not page.is_xml:
        return _get_useful_links_from_soup(page)
    links = []
    if page is None:
        if soup is None:
            return []
        page = str(soup)
    if not isinstance(page, str):
        page = str(page)

    tree = get_tree(page)
    if tree is None:
        return []

    # remove related content sections
    for marker, xpath in _USEFUL_LINKS_BAD_SECTIONS:
        if marker in page:
            for bad_section in xpath(tree):
                bad_section.clear()

    # now get the links
    link_elements = _ALL_A_XPATH(tree)

    for link in link_elements:
        # NFC: a page may spell accents decomposed (e + U+0301, PhareSST's "Te&#769;le&#769;charger"), which never
        # equals the precomposed literals the anchor checks use ("télécharger"); oxjob #937
        raw_text = (link.text or "") if not len(link) else "".join(link.itertext())
        if not raw_text.isascii():
            raw_text = unicodedata.normalize('NFC', raw_text)
        link_text = raw_text.strip().lower()
        attrib = link.attrib
        if link_text:
            link.anchor = link_text
            if "href" in attrib:
                link.href = attrib["href"]
        elif "data-tooltip" in attrib and 'download pdf' in attrib['data-tooltip'].lower():
            link.anchor = attrib['data-tooltip']
            if 'href' in attrib:
                link.href = attrib['href']
        elif 'title' in attrib and ('download fulltext' in attrib['title'].lower() or 'download pdf' in attrib['title'].lower()):
            link.anchor = 'title: {}'.format(attrib['title'])
            if 'href' in attrib:
                link.href = attrib['href']
        elif 'href' in attrib and '?create_pdf_query' in attrib['href'].lower():
            link.anchor = 'pdf_generator'
            link.href = attrib['href']
        else:
            # also a useful link if it has a solo image in it, and that image includes "pdf" in its filename
            if len(link) == 1:
                link_insides = link[0]
                if link_insides.tag == "img":
                    if "src" in link_insides.attrib and "pdf" in link_insides.attrib["src"]:
                        link.anchor = "image: {}".format(link_insides.attrib["src"])
                        if "href" in attrib:
                            link.href = attrib["href"]

        if hasattr(link, "anchor") and hasattr(link, "href"):
            links.append(link)

    # parent classes are used to find the pdf download links
    if "pdf-" in page or "PDF-" in page or "Pdf-" in page or "pdf-" in page.lower():
        for link in link_elements:
            parent = link.getparent()
            if parent is not None:
                pclass = parent.attrib.get("class")
                if pclass:
                    pl = pclass.lower()
                    if "pdf-download" in pl or "pdf-container" in pl:
                        links.append(DuckLink(href=link.attrib.get("href"), anchor=link.text_content()))

    links += get_pdf_links_from_buttons(page)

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


_HREF_WHITELIST_LOWER = (
    '190317_maintext_figures_jnnp.pdf',
    'using%20google%20forms%20to%20track%20library%20space%20usage%20w%20figures.pdf',
)

_HREF_WHITELIST_RE = re.compile(
    r'(?:^|onlinelibrary\.wiley\.com)/doi/(?:pdfdirect|pdf|epdf)/10\.1002/[^?#\s"\'<>]+\.fmatter(?:[?#].*)?$'
    r'|^https?://api\.taylorfrancis\.com/content/books/[^?#]+/download\?'
    r'(?=[^#]*\bidentifierName=doi\b)'
    r'(?=[^#]*\bidentifierValue=10\.)'
    r'(?=[^#]*\btype=googlepdf\b).*$',
    re.IGNORECASE,
)

_HREF_BLACKLIST_WORDS = (
    "/eab/",
    "/suppl_file/",
    "supplementary+file",
    "showsubscriptions",
    "/faq",
    "{{",
    "cdt-flyer",
    "figures",
    "price-lists",
    "aaltodoc_pdf_a.pdf",
    "janssenmd.com",
    "community-register",
    "quickreference",
    "libraryrequestform",
    "iporeport",
    "no_local_copy",
    ".zip",
    "/files-archive",
    ".gz",
    ".tar.",
    "/doi/full/10.1642",
    "hyke.org",
    "&rendering=",
    ".fmatter",
    "/samples/",
    "letter_to_publisher",
    "first-page",
    "lib_rec_form",
    "ebook-flyer",
    "accesorestringido",
    "/productflyer/",
    "/author_agreement",
    "supinfo.pdf",
    "/appendix",
    "content_policy.pdf",
    "booktoc.pdf",
    "bookbackmatter.pdf",
    "publishers-catalogue",
    "_toc_",
    "adobe.com/products/acrobat",
    "featured-article-pdf",
    "modern-slavery-act-statement.pdf",
    "deposit_agreement",
    "/product_flyer/",
    "links.lww.com/jbjs/f791",
    "ctr_media_kit",
    "ctr_advertising_rates",
    "format=googlepreviewpdf",
    "type=googlepdf",
    "guide_authors",
    "_toc.pdf",
    "_bookbackmatter.pdf",
    "_booktoc.pdf",
    "-supplement.pdf",
    "ethicspolicy.pdf",
    "coi_disclosure.pdf",
    "_leaflet.pdf",
    "user-manual.pdf",
    "table_final.pdf",
    "/doi/full/10.18553/jmcp.",
    "bilkent-research-paper.pdf",
    "guia_busquedas_avanzadas.pdf",
    "pdfs/2017-legacy-1516816496183.pdf",
    "termsofuse.pdf",
    "javascript:void",
    "/downloadsummary/",
    "wos000382116900027.pdf",
)

_HREF_BLACKLIST_RE = re.compile("|".join(re.escape(w) for w in _HREF_BLACKLIST_WORDS))

_HREF_BAD_PATTERNS_RE = re.compile(
    r'jmir_v[a-z0-9]+_app\d+\.pdf'
    r'|/(?:usage|downloads?)[-_]?(?:metrics|statistics|stats)(?:[/?#]|$)'
    r'|nationalacademies\.org/projects/[^/?#]+/download-bios(?:[/?#]|$)',
    re.IGNORECASE,
)

_ANCHOR_BLACKLIST_WORDS = (
    "user",
    "guide",
    "checklist",
    "abstracts",
    "downloaded publications",
    "metadata from the pdf file",
    "récupérer les métadonnées à partir d'un fichier pdf",
    "bulk downloads",
    "license agreement",
    "masthead",
    "download statistics",
    "supplement",
    "figure",
    "faq",
    "download mods",
    "bibtex citations",
    "ris citations",
    "acs activeview pdf",
    "submission form",
    "sample pages",
    "download this page",
    "download left page",
    "download right page",
    "author agreement",
    "map to our office",
    "download flyer",
    "download extract",
    "call for papers",
    "view pdf flyer",
    "full text html",
    "submitting an item to the open research repository",
    "download our catalogue",
    "reprint order form",
    "cost confirmation and order form",
)

_ANCHOR_BLACKLIST_RE = re.compile("|".join(re.escape(w) for w in _ANCHOR_BLACKLIST_WORDS))

_KNOWN_BAD_HOST_RE = re.compile(
    r'^https?://(?:repositorio\.uchile\.cl/handle|dial\.uclouvain\.be'
    r'|(?:www)?\.goodfellowpublishers\.com|(?:www)?\.intellectbooks\.com'
    r'|philpapers.org/rec/FISBAI|eresearch\.qmu\.ac\.uk/)'
)
_BAD_META_PDF_LINKS_RE = re.compile(
    r'^https?://(?:cora\.ucc\.ie/bitstream/|zefq-journal\.com/|www\.nowpublishers\.com/)'
    r'|^https://dsa\.fullsight\.org/api/v1/'
)
_BAD_META_PDF_SITES_RE = re.compile(
    r'^https?://(?:researchonline\.federation\.edu\.au/vital/access/manager/Repository/'
    r'|www.dora.lib4ri.ch/[^/]*/islandora/object/'
    r'|ifs\.org\.uk/publications/'
    r'|ogma\.newcastle\.edu\.au'
    r'|cjon\.ons\.org'
    r'|nowpublishers\.com'
    r'|dspace\.library\.uu\.nl)'
)


def has_bad_href_word(href):
    if is_not_pdf_file(href):  # skip to the next candidate link, not to no PDF at all
        return True
    href_lower = href.lower()
    for good_word in _HREF_WHITELIST_LOWER:
        if good_word in href_lower:
            return False

    if _HREF_WHITELIST_RE.search(href):
        return False

    if _HREF_BLACKLIST_RE.search(href_lower):
        return True

    if _HREF_BAD_PATTERNS_RE.search(href):
        return True

    return False


def has_bad_anchor_word(anchor_text):
    return bool(_ANCHOR_BLACKLIST_RE.search(anchor_text.lower()))


def is_known_bad_link(resolved_url, link: DuckLink):
    if _KNOWN_BAD_HOST_RE.search(resolved_url):
        if re.search(r'^https?://repositorio\.uchile\.cl/handle', resolved_url):
            return re.search(r'item_\d+\.pdf', link.href or '')
        if re.search(r'^https?://dial\.uclouvain\.be', resolved_url):
            return re.search(r'downloader\.php\?.*disclaimer=', link.href or '')
        if re.search(r'^https?://(?:www)?\.goodfellowpublishers\.com', resolved_url):
            return re.search(r'free_files/', link.href or '', re.IGNORECASE)
        if re.search(r'^https?://(?:www)?\.intellectbooks\.com', resolved_url):
            return re.search(r'_nfc', link.href or '', re.IGNORECASE)
        if re.search(r'^https?://philpapers.org/rec/FISBAI', resolved_url):
            return link.href and link.href.endswith('FISBAI.pdf')
        if re.search(r'^https?://eresearch\.qmu\.ac\.uk/', resolved_url):
            return link.href and 'appendix.pdf' in link.href

    if link.anchor == '<meta citation_pdf_url>':
        if _BAD_META_PDF_LINKS_RE.search(link.href or ''):
            return True
        if _BAD_META_PDF_SITES_RE.search(resolved_url or ''):
            return True

    if link.href == 'https://dsq-sds.org/article/download/298/345':
        return True

    return False

_JS_PDF_PATTERNS = (
    ('"pdfUrl":"', re.compile(r'"pdfUrl":"(.*?)"')),
    ('"exportPdfDownloadUrl":', re.compile(r'"exportPdfDownloadUrl": ?"(.*?)"')),
    ('"downloadPdfUrl":"', re.compile(r'"downloadPdfUrl":"(.*?)"')),
    ('"fullTextPdfUrl":"', re.compile(r'"fullTextPdfUrl":"(.*?)"')),
)
_JS_PDF_BYTE_HINTS = (
    b'"pdfUrl":"',
    b'"exportPdfDownloadUrl":',
    b'"downloadPdfUrl":"',
    b'"fullTextPdfUrl":"',
)
_JS_PDF_STR_HINTS = (
    '"pdfUrl":"',
    '"exportPdfDownloadUrl":',
    '"downloadPdfUrl":"',
    '"fullTextPdfUrl":"',
)


def get_pdf_from_javascript(page, soup=None):
    if page is None:
        if soup is None:
            return None
        if type(soup) is IndexedSoup:
            if not soup.raw_might_contain_any_bytes(_JS_PDF_BYTE_HINTS):
                return None
            if soup._str_cache is None:
                # BS4 escapes '"' to '&quot;' inside attribute values, so literal
                # '"pdfUrl":"' etc. in str(soup) can only appear in text/script/comment nodes.
                h0, h1, h2, h3 = _JS_PDF_STR_HINTS
                found_hint = False
                if soup._c_mode and soup._c_root is not None:
                    for el in soup._c_root.iter():
                        t = el.text
                        if t and '"' in t and (h0 in t or h1 in t or h2 in t or h3 in t):
                            found_hint = True
                            break
                        tl = el.tail
                        if tl and '"' in tl and (h0 in tl or h1 in tl or h2 in tl or h3 in tl):
                            found_hint = True
                            break
                else:
                    _str = str
                    _Tag = Tag
                    stack = [soup._ch if soup._ch is not None else soup.contents]
                    while stack:
                        for node in stack.pop():
                            tn = type(node)
                            if tn is _Tag:
                                sub = node._ch
                                if sub is None:
                                    sub = node.contents
                                if sub:
                                    stack.append(sub)
                            elif isinstance(node, _str):
                                if '"' in node and (h0 in node or h1 in node or h2 in node or h3 in node):
                                    found_hint = True
                                    break
                        if found_hint:
                            break
                if not found_hint:
                    return None
        page = str(soup)
    for hint, pattern in _JS_PDF_PATTERNS:
        if hint in page:
            m = pattern.search(page)
            if m:
                return DuckLink(href=decode_escaped_href(m.group(1)), anchor="JavaScript PDF")
    return None


_SD_META_PII_RE = re.compile(r'<meta\s+content="([^"]+)"\s+name="citation_pii"')
_SD_JSON_PII_RE = re.compile(r'"pii":"([^"]+)"')
_SD_JSON_MD5_RE = re.compile(r'"md5":"([^"]+)"')
_SD_JSON_PID_RE = re.compile(r'"pid":"([^"]+)"')
_SD_PDF_URL_RE = re.compile(
    r'(https://www\.sciencedirect\.com/science/article/pii/[A-Za-z0-9]+/pdf(?:ft)?(?:\?[^"\'&\s]+)?)'
)


def find_sciencedirect_pdf_link(resolved_url, soup, page_with_scripts=None):
    """
    Find PDF link specifically for ScienceDirect pages
    """
    if "sciencedirect.com" not in resolved_url:
        return None

    # First check for the ViewPDF link in the accessbar
    pdf_links = soup.select('.ViewPDF a')
    if pdf_links:
        href = pdf_links[0].get('href')
        # If href is directly available
        if href and href.startswith('http'):
            return DuckLink(href=href, anchor="View PDF")

    if type(soup) is IndexedSoup and soup._str_cache is None:
        meta_pii = soup.find('meta', attrs={'name': 'citation_pii'})
        if meta_pii is not None:
            m_attrs = meta_pii.attrs
            pii_val = m_attrs.get('content')
            if (
                isinstance(pii_val, str)
                and pii_val
                and '"' not in pii_val
                and '&' not in pii_val
                and '<' not in pii_val
                and '>' not in pii_val
                and not any('content' < k < 'name' for k in m_attrs)
                and not soup.raw_might_contain('"md5":"')
            ):
                return DuckLink(
                    href=f"https://www.sciencedirect.com/science/article/pii/{pii_val}/pdf",
                    anchor="ScienceDirect PDF",
                )
        elif (
            not soup.raw_might_contain('"pii":"')
            and not soup.raw_might_contain('sciencedirect.com/science/article/pii/')
        ):
            return None

    # If no direct link, construct the PDF URL from page metadata
    page_str = str(soup)

    # Extract the pii value (article identifier)
    pii_match = _SD_META_PII_RE.search(page_str)
    if not pii_match:
        pii_match = _SD_JSON_PII_RE.search(page_str)

    if pii_match:
        pii = pii_match.group(1)

        # For ScienceDirect, we can construct the PDF URL with a standard pattern
        # The format is typically:
        # https://www.sciencedirect.com/science/article/pii/{PII}/pdfft?md5={MD5_HASH}&pid={PID}

        # First, try to find these values in the page
        md5_match = _SD_JSON_MD5_RE.search(page_str)
        pid_match = _SD_JSON_PID_RE.search(page_str)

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
    pdf_url_pattern = _SD_PDF_URL_RE.search(page_str)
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
    og_url = soup.find('meta', attrs={'property': 'og:url'})
    hosts = [urlparse(resolved_url or '').hostname or '',
             urlparse(og_url.get('content', '') if og_url else '').hostname or '']
    return any(h.lower().endswith('suigeneris-verlag.ch') for h in hosts)


def find_suigeneris_book_pdf_link(resolved_url, soup):
    """(True, the page's own book's OA-PDF link or None) for a sui generis book page; (False, None) otherwise."""
    page = soup.find('div', class_='detail_page_buecher', attrs={'data-book': True})
    if page is None or not is_suigeneris_page(resolved_url, soup):
        return False, None
    book = (page.get('data-book') or '').strip()
    block = soup.find('div', class_=f'content_slug_{book}') if book else None
    link = block.find('a', class_='download_oa', href=True) if block is not None else None
    if link is None or not link['href'].strip():
        return True, None
    return True, DuckLink(href=link['href'].strip(), anchor='OA-PDF')


_OCLC_URL_RE = re.compile(r'^https?://(www\.)?oclc\.org')
_RUDMET_URL_RE = re.compile(r'^https?://(www\.)?rudmet\.ru/journal/')
_RUDMET_HREF_RE = re.compile(r'^https?://(www\.)?rudmet\.net/media/articles/.*\.pdf$')
_UU_DSPACE_URL_RE = re.compile(r'^https?://dspace\.library\.uu\.nl/')
_VERSION_LABEL_RE = re.compile(
    r'^(?:submitted|accepted|published) version(?:\s+\([0-9.,gmkb ]+\))?$'
)


def find_pdf_link(resolved_url, soup, page_with_scripts=None) -> DuckLink:
    from parseland_lib.publisher.parsers.utp import UniversityOfTorontoPress
    # before looking in links, look in meta for the pdf link
    # = open journal http://onlinelibrary.wiley.com/doi/10.1111/j.1461-0248.2011.01645.x/abstract
    # = open journal http://doi.org/10.1002/meet.2011.14504801327
    # = open repo http://hdl.handle.net/10088/17542
    # = open http://handle.unsw.edu.au/1959.4/unsworks_38708 cc-by

    if "sciencedirect.com" in resolved_url:
        sd_link = find_sciencedirect_pdf_link(resolved_url, soup, page_with_scripts)
        if sd_link:
            return sd_link

    is_sg_book_page, sg_link = find_suigeneris_book_pdf_link(resolved_url, soup)
    if is_sg_book_page:
        return sg_link

    def _is_pdf_shaped(l) -> bool:
        h = (l.href or "").lower()
        return (
            "/pdf" in h
            or "/epdf" in h
            or "pdfft" in h
            or ".pdf" in h
            or "downloadpdf" in h
        )

    meta_link = get_pdf_in_meta(None, soup=soup)
    if meta_link is not None and _is_pdf_shaped(meta_link):
        if (
            not is_known_bad_link(resolved_url, meta_link)
            and not is_purchase_link(meta_link)
            and not has_bad_anchor_word(meta_link.anchor)
            and not has_bad_href_word(meta_link.href)
            and not (meta_link.href and "\n" in meta_link.href and 'securityanddefence.pl' not in meta_link.href)
            and not meta_link.href.startswith('#')
            and meta_link.anchor and "pdf" in meta_link.anchor.lower()
            and not ("epdf" in meta_link.href and UniversityOfTorontoPress(soup).is_publisher_specific_parser())
        ):
            return meta_link

    js_link = get_pdf_from_javascript(page_with_scripts, soup=soup)
    links = [l for l in (meta_link, js_link) if l is not None] + get_useful_links(None, soup=soup)

    pdf_shaped = [l for l in links if _is_pdf_shaped(l)]
    others = [l for l in links if not _is_pdf_shaped(l)]
    links = (pdf_shaped + others)[:50]  # limit to 50 links

    is_utp = None
    allow_fulltext_anchor = None
    is_oclc = bool(_OCLC_URL_RE.search(resolved_url)) if 'oclc.org' in resolved_url else False
    is_aida = "aida-itea.org" in resolved_url
    is_rudmet = bool(_RUDMET_URL_RE.search(resolved_url)) if 'rudmet.ru' in resolved_url else False
    is_uu_dspace = bool(_UU_DSPACE_URL_RE.search(resolved_url)) if 'dspace.library.uu.nl' in resolved_url else False

    for link in links:
        href = link.href or ''
        if href.startswith('#'):
            continue
        anchor = link.anchor or ''
        al = anchor.lower() if anchor else ''
        # Fast positive gate: skip expensive blacklist/whitelist checks when this link
        # cannot match any positive PDF condition below.
        could_match = (
            ("pdf" in al)
            or (("download" in anchor or "télécharger" in anchor) and "citation" not in anchor)
            or ("/bitstreams/" in href and href.rstrip("/").endswith("/download"))
            or ("full text" in al or 'текст статьи' in al)
            or (is_oclc and href.endswith('.pdf') and ('download' in al or 'read' in al))
            or (is_aida and "pdf" in href)
            or (is_rudmet and bool(_RUDMET_HREF_RE.search(href)))
            or (is_uu_dspace and 'open access version via utrecht university repository' in al)
        )
        if not could_match:
            for img in link.findall(".//img"):
                try:
                    if "pdf" in img.attrib["src"].lower() or "pdf" in img.attrib["class"].lower():
                        could_match = True
                        break
                except KeyError:
                    pass
        if not could_match:
            if type(link) is _SoupLinkProxy:
                tval = link._tag.attrs.get("title")
                if tval is not None:
                    tstr = tval if type(tval) is str else (" ".join(tval) if type(tval) is list else str(tval))
                    if "pdf" in tstr.lower() or "download/pdf" in href:
                        could_match = True
            else:
                try:
                    if "pdf" in link.attrib["title"].lower() or "download/pdf" in href:
                        could_match = True
                except KeyError:
                    pass
        if not could_match and al and 'version' in al and '.pdf' in href.lower():
            href_l = href.lower()
            if (href_l.endswith('.pdf') or '.pdf?' in href_l) and _VERSION_LABEL_RE.match(al):
                could_match = True
        if not could_match:
            continue

        if is_known_bad_link(resolved_url, link):
            continue

        if is_purchase_link(link):
            continue

        # there are some links that are SURELY NOT the pdf for this article
        if has_bad_anchor_word(link.anchor):
            continue

        # there are some links that are SURELY NOT the pdf for this article
        if has_bad_href_word(link.href):
            continue

        # don't include links with newlines
        if link.href and "\n" in link.href and not any(s in link.href for s in [
            'securityanddefence.pl'
        ]):
            continue

        if link.href.startswith('#'):
            continue

        # download link ANCHOR text is something like "manuscript.pdf" or like "PDF (1 MB)"
        # = open repo http://hdl.handle.net/1893/372
        # = open repo https://research-repository.st-andrews.ac.uk/handle/10023/7421
        # = open repo http://dro.dur.ac.uk/1241/
        if link.anchor and "pdf" in link.anchor.lower():
            # handle https://utpjournals.press/doi/full/10.3138/tjt-2021-0016
            if "epdf" in link.href:
                if is_utp is None:
                    is_utp = UniversityOfTorontoPress(soup).is_publisher_specific_parser()
                if is_utp:
                    continue
            return link

        # button says download
        # = open repo https://works.bepress.com/ethan_white/45/
        # = open repo http://ro.uow.edu.au/aiimpapers/269/
        # = open repo http://eprints.whiterose.ac.uk/77866/
        if "download" in link.anchor or "télécharger" in link.anchor:
            if "citation" in link.anchor:
                pass
            else:
                return link

        # DSpace 7 bitstream download links
        # = open repo https://openrepository.aut.ac.nz/items/3d5db77d-22ff-44b4-b460-6b5949e958a7
        if link.href and "/bitstreams/" in link.href and link.href.rstrip("/").endswith("/download"):
            return link

        # want it to match for this one https://doi.org/10.2298/SGS0603181L
        # but not this one: 10.1097/00003643-201406001-00238
        if link.anchor:
            al = link.anchor.lower()
            if "full text" in al or 'текст статьи' in al:
                if allow_fulltext_anchor is None:
                    if is_utp is None:
                        is_utp = UniversityOfTorontoPress(soup).is_publisher_specific_parser()
                    has_wkhealth = False
                    if not is_utp:
                        metas = soup._get_index().by_tag.get("meta", ()) if type(soup) is IndexedSoup else soup.find_all("meta")
                        for m in metas:
                            mn = m.attrs.get("name")
                            if mn and "wkhealth" in mn:
                                has_wkhealth = True
                                break
                    allow_fulltext_anchor = not is_utp and not has_wkhealth
                if allow_fulltext_anchor:
                    return link

        # https://www.oclc.org/research/publications/2020/resource-discovery-twenty-first-century-library.html
        if (
            is_oclc
            and link.href and link.href.endswith('.pdf')
            and link.anchor and ('download' in link.anchor.lower() or 'read' in link.anchor.lower())
        ):
            return link

        # https://www.aida-itea.org/index.php/revista-itea/contenidos?idArt=911&lang=esp
        if is_aida and "pdf" in link.href:
            return link

        # http://www.rudmet.ru/journal/2021/article/33922/?language=en
        if is_rudmet and link.href and _RUDMET_HREF_RE.search(link.href):
            return link

        # https://dspace.library.uu.nl/handle/1874/354530
        # https://dspace.library.uu.nl/handle/1874/383562
        if (
            is_uu_dspace
            and link.anchor and 'open access version via utrecht university repository' in link.anchor.lower()
        ):
            return link


        # download link is identified with an image
        for img in link.findall(".//img"):
            try:
                if "pdf" in img.attrib["src"].lower() or "pdf" in img.attrib["class"].lower():
                    return link
            except KeyError:
                pass

        try:
            if "pdf" in link.attrib["title"].lower():
                return link
            if "download/pdf" in link.href:
                return link
        except KeyError:
            pass

        href = link.href or ''
        if '.pdf' in href.lower():
            href_l = href.lower()
            if href_l.endswith('.pdf') or '.pdf?' in href_l:
                anchor = link.anchor or ''
                if anchor and 'version' in anchor.lower() and _VERSION_LABEL_RE.match(anchor.lower()):
                    return link

    return None


def get_link_target(url, base_url, strip_jsessionid=True):
    if strip_jsessionid:
        url = strip_jsessionid_from_url(url)
    if base_url:
        url = urljoin(base_url, url)
    return url


_CLEAN_PDF_URL_REPLACEMENTS = tuple(
    (re.compile(pat), old, new)
    for pat, old, new in (
        (r'https?://recyt\.fecyt\.es/index\.php/EPI/article/view/', '/article/view/', '/article/download/'),
        (r'https?://(www\.)?(mitpressjournals\.org|journals\.uchicago\.edu)/doi/full/10\.+', '/doi/full/', '/doi/pdf/'),
        (r'https?://(www\.)?ascopubs\.org/doi/full/10\.+', '/doi/full/', '/doi/pdfdirect/'),
        (r'https?://(www\.)?(ahajournals\.org|journals\.sagepub\.com)/doi/reader/10\..+', '/doi/reader/', '/doi/pdf/'),
        (r'https?://(www\.)?tandfonline\.com/doi/full/10\..+', '/doi/full/', '/doi/pdf/'),
        (r'https?://(www\.)?tandfonline\.com/doi/abs/10\..+', '/doi/abs/', '/doi/pdf/'),
        (r'https?://(www\.)?(tandfonline\.com|ajronline\.org|pubs\.acs\.org|royalsocietypublishing\.org)/doi/epdf/10\..+', '/doi/epdf/', '/doi/pdf/'),
        (r'https?://(www\.)?onlinelibrary\.wiley\.com/doi/epdf/10\..+', '/epdf/', '/pdfdirect/'),
        (r'https?://(journals\.)?healio\.com/doi/epdf/10\..+', '/doi/epdf/', '/doi/pdf/'),
        (r'https?://(pubs\.)?rsna\.org/doi/epdf/10\..+', '/doi/epdf/', '/doi/pdf/'),
    )
)


def clean_pdf_url(pdf_url, pdf_download_link):
    if '/doi/' in pdf_url or 'recyt.fecyt.es' in pdf_url:
        for pattern, old, new in _CLEAN_PDF_URL_REPLACEMENTS:
            if pattern.match(pdf_url):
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
    if page is None:
        return []
    if not isinstance(page, str):
        page = str(page)
    if ".pdf" not in page:
        return []
    page_l = page.lower()
    if "<button" not in page_l or "onclick" not in page_l:
        return []
    tree = get_tree(page)
    pdf_links = []
    if tree is not None:
        for button in _BUTTON_ONCLICK_XPATH(tree):
            onclick = button.attrib.get("onclick", "")
            match = _BUTTON_PDF_RE.search(onclick)
            if match:
                pdf_links.append(DuckLink(href=match.group(1), anchor="<button onclick>"))
    return pdf_links


def find_doc_download_link(page, soup=None):
    if page is None:
        if soup is None:
            return None
        if type(soup) is IndexedSoup and not soup.raw_might_contain_ci(b".doc"):
            return None
    else:
        if not isinstance(page, str):
            page = str(page)
        if ".doc" not in page and ".DOC" not in page and ".Doc" not in page:
            try:
                if b".doc" not in page.encode("utf-8").translate(_TRANS_LOWER):
                    return None
            except UnicodeEncodeError:
                if ".doc" not in page.lower():
                    return None
    for link in get_useful_links(page, soup=soup):
        # = open repo https://lirias.kuleuven.be/handle/123456789/372010
        if ".doc" not in link.href and ".doc" not in link.anchor:
            continue

        # there are some links that are FOR SURE not the download for this article
        if has_bad_href_word(link.href):
            continue

        if has_bad_anchor_word(link.anchor):
            continue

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
